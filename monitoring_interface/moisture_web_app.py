import os
import time
import json
import socket
import threading
from flask import Flask, render_template, jsonify, request, send_from_directory
from threading import Thread
from datetime import datetime, timedelta

# Web uygulama konfigürasyonu
app = Flask(__name__)
app.config['SECRET_KEY'] = 'moisture_monitor_secret_key'

# Global değişkenler
soil_moisture = 0
last_moisture_update = 0
pump_status = False
manual_activations = []
moisture_history = []
esp32_ip = None
UDP_PORT = 3333

# Veri kaydetme ve yükleme işlemleri
DATA_DIR = "web_data"
HISTORY_FILE = os.path.join(DATA_DIR, "moisture_history.json")
ACTIVATIONS_FILE = os.path.join(DATA_DIR, "manual_activations.json")

# Veri dizinini oluştur
if not os.path.exists(DATA_DIR):
    os.makedirs(DATA_DIR)

# Veri yükleme işlemleri
def load_data():
    global moisture_history, manual_activations
    
    # Nem geçmişi yükle
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, 'r') as f:
                moisture_history = json.load(f)
        except:
            moisture_history = []
    
    # Manuel aktivasyon geçmişi yükle
    if os.path.exists(ACTIVATIONS_FILE):
        try:
            with open(ACTIVATIONS_FILE, 'r') as f:
                manual_activations = json.load(f)
        except:
            manual_activations = []

# Veri kaydetme işlemleri
def save_moisture_history():
    global moisture_history
    
    # Son 7 günlük veriyi sakla
    cutoff = (datetime.now() - timedelta(days=7)).timestamp()
    filtered_history = [item for item in moisture_history if item['timestamp'] > cutoff]
    
    with open(HISTORY_FILE, 'w') as f:
        json.dump(filtered_history, f)

def save_manual_activations():
    global manual_activations
    
    # Son 50 aktivasyonu sakla
    if len(manual_activations) > 50:
        manual_activations = manual_activations[-50:]
    
    with open(ACTIVATIONS_FILE, 'w') as f:
        json.dump(manual_activations, f)

# UDP iletişim fonksiyonları
def send_command_to_esp32(command):
    """ESP32'ye komut gönderir"""
    global esp32_ip
    
    if not esp32_ip:
        return False
    
    try:
        # UDP soketi oluştur
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        
        # Komutu gönder
        sock.sendto(command.encode('utf-8'), (esp32_ip, UDP_PORT))
        
        print(f"[Web] Komut gönderildi: {command} -> {esp32_ip}:{UDP_PORT}")
        return True
    
    except Exception as e:
        error_msg = f"[Web] Komut gönderme hatası: {e}"
        print(error_msg)
        return False
    
    finally:
        sock.close()

# Ana sayfa
@app.route('/')
def index():
    return render_template('moisture_dashboard.html')

# Statik dosyalar için rota
@app.route('/static/<path:path>')
def send_static(path):
    return send_from_directory('static', path)

# Mevcut nem ve pompa durumu için API
@app.route('/api/current_data')
def current_data():
    global soil_moisture, last_moisture_update, pump_status
    
    # Eğer son nem güncellemesi 60 saniyeden eskiyse, durumu "bilinmiyor" olarak işaretle
    moisture_age = time.time() - last_moisture_update if last_moisture_update > 0 else float('inf')
    moisture_status = "unknown" if moisture_age > 60 else get_moisture_status(soil_moisture)
    
    return jsonify({
        'moisture': soil_moisture,
        'moisture_status': moisture_status,
        'last_update': int(last_moisture_update * 1000) if last_moisture_update > 0 else 0,  # JavaScript timestamp (milisaniye)
        'pump_status': pump_status,
        'connected': esp32_ip is not None
    })

# Nem geçmişi için API
@app.route('/api/moisture_history')
def get_moisture_history():
    # İstemciye JSON formatında nem geçmişini döndür
    return jsonify(moisture_history)

# Manuel aktivasyon geçmişi için API
@app.route('/api/manual_activations')
def get_manual_activations():
    # İstemciye JSON formatında manuel aktivasyon geçmişini döndür
    return jsonify(manual_activations)

# Pompayı manüel olarak kontrol etmek için API
@app.route('/api/pump_control', methods=['POST'])
def pump_control():
    global pump_status, manual_activations, soil_moisture
    
    action = request.json.get('action')
    if action not in ['on', 'off']:
        return jsonify({'status': 'error', 'message': 'Invalid action'}), 400
    
    if not esp32_ip:
        return jsonify({'status': 'error', 'message': 'ESP32 not connected'}), 503
    
    command = f"PUMP:{action.upper()}"
    success = send_command_to_esp32(command)
    
    if success:
        pump_status = (action == 'on')
        
        # Manuel aktivasyonu kaydet
        timestamp = time.time()
        activation = {
            'timestamp': timestamp,
            'date': datetime.fromtimestamp(timestamp).strftime('%Y-%m-%d %H:%M:%S'),
            'action': action,
            'moisture': soil_moisture
        }
        manual_activations.append(activation)
        save_manual_activations()
        
        # Ana uygulamaya bildirim gönder (socketle veya dosya üzerinden)
        notify_main_app(action, "web")
        
        return jsonify({
            'status': 'success', 
            'message': f'Pump turned {action}',
            'pump_status': pump_status
        })
    else:
        return jsonify({'status': 'error', 'message': 'Failed to send command'}), 500

# Nem ölçümü istemek için API
@app.route('/api/request_moisture', methods=['POST'])
def request_moisture():
    if not esp32_ip:
        return jsonify({'status': 'error', 'message': 'ESP32 not connected'}), 503
    
    success = send_command_to_esp32("SOIL:READ")
    
    if success:
        return jsonify({'status': 'success', 'message': 'Moisture measurement requested'})
    else:
        return jsonify({'status': 'error', 'message': 'Failed to send command'}), 500

# Yardımcı fonksiyonlar
def get_moisture_status(moisture):
    """Nem değerine göre durum metni"""
    if moisture < 30:
        return "critical"
    elif moisture < 50:
        return "low"
    elif moisture < 70:
        return "normal"
    else:
        return "high"

def update_moisture(value):
    """Nem değerini güncelle ve geçmişe ekle"""
    global soil_moisture, last_moisture_update, moisture_history
    
    soil_moisture = value
    last_moisture_update = time.time()
    
    # Geçmişe ekle (saatte bir değer)
    if not moisture_history or time.time() - moisture_history[-1]['timestamp'] >= 3600:
        moisture_history.append({
            'timestamp': last_moisture_update,
            'date': datetime.fromtimestamp(last_moisture_update).strftime('%Y-%m-%d %H:%M'),
            'value': soil_moisture
        })
        save_moisture_history()

def update_pump_status(status):
    """Pompa durumunu güncelle"""
    global pump_status
    pump_status = status

def notify_main_app(action, source="web"):
    """Ana uygulamaya bildirim gönder"""
    # Manuel web aktivasyonu için özel bir dosya kullan
    notification_file = os.path.join(DATA_DIR, "web_notification.json")
    notification = {
        'timestamp': time.time(),
        'action': action,
        'source': source
    }
    
    with open(notification_file, 'w') as f:
        json.dump(notification, f)

# Web uygulamasını başlat
def start_web_server(host='0.0.0.0', port=5000, debug=False):
    # Verileri yükle
    load_data()
    
    # Flask uygulamasını başlat
    app.run(host=host, port=port, debug=debug, use_reloader=False)

# Ana uygulama entegrasyonu için bu işlevleri dışa aktar
def set_esp32_ip(ip):
    global esp32_ip
    esp32_ip = ip

def set_moisture(value):
    update_moisture(value)

def set_pump_status(status):
    update_pump_status(status)

# Bu dosya direkt çalıştırılırsa web server'ı başlat
if __name__ == '__main__':
    start_web_server(debug=True) 