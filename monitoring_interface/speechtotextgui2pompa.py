import socket
import threading
import queue
import time
import numpy as np
import os
import wave
from datetime import datetime
import io
import tkinter as tk
from tkinter import ttk, scrolledtext, messagebox, filedialog
import requests
import json
import pygame  # Ses çalmak için kullanacağız
import winsound  # Windows bip sesleri için

# Google Speech-to-Text için gerekli kütüphaneler
from google.cloud import speech
from google.oauth2 import service_account

try:
    from gtts import gTTS  # Google Text-to-Speech
except ImportError:
    messagebox.showwarning("Uyarı", "Google Text-to-Speech (gTTS) kütüphanesi yüklü değil. Metinden sese dönüştürme özelliği devre dışı olacak. Yüklemek için: pip install gtts")
    gTTS = None

# Alternatif Text-to-Speech kütüphanesi
try:
    import pyttsx3  # Alternatif Text-to-Speech kütüphanesi
except ImportError:
    pyttsx3 = None
    print("pyttsx3 kütüphanesi yüklü değil. Yüklemek için: pip install pyttsx3")

def get_local_ip():
    """Bilgisayarın yerel IP adresini alır"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        return ip
    except Exception as e:
        print(f"IP adresi alınamadı: {e}")
        return "127.0.0.1"
    finally:
        s.close()

# ===== SES AYARLARI =====
SAMPLE_RATE = 16000      # ESP32'deki örnekleme hızıyla aynı olmalı
CHANNELS = 1             # Mono ses
DTYPE = np.int16         # 16-bit ses
AUDIO_QUEUE_SIZE = 100   # Ses tamponu kuyruk boyutu

# ===== UDP AYARLARI =====
UDP_PORT = 4444          # ESP32 ile aynı port olmalı

# ===== GOOGLE SPEECH API AYARLARI =====
CREDENTIALS_FILE = "google_credentials.json"  # Google Cloud servis hesabı kimlik bilgileri dosyası
TRANSCRIPTION_THRESHOLD = 5  # Kaç saniye ses topladıktan sonra transcription yapılacak - bunu kısalttım
WAKE_WORD_THRESHOLD = 3  # Uyanma kelimesi için ses toplama eşiği (saniye)
WAKE_WORDS = ["assistant", "hello assistant", "hey system"]  # Uyanma kelimeleri

# ===== OLLAMA AYARLARI =====
OLLAMA_API_URL = "http://127.0.0.1:11434/api/generate"  # Ollama API URL'si
OLLAMA_MODEL = "phi3:mini"  # Daha küçük ve hızlı model (phi3:mini)
OLLAMA_FAST_MODEL = "phi3:mini"  # Aynı modeli kullan, phi2 hata veriyor
CHAT_CONTEXT = []  # Sohbet geçmişi
MAX_TOKENS = 50  # Maksimum token sayısını azaltalım
TEMPERATURE = 0.3  # Düşük sıcaklık değeri daha tutarlı ve hızlı çıktılar için

# ===== KOMUT AYARLARI =====
COMMAND_KEYWORDS = {
    "pump": {
        "on": "PUMP:ON",
        "start": "PUMP:ON",
        "activate": "PUMP:ON",
        "off": "PUMP:OFF",
        "stop": "PUMP:OFF",
        "deactivate": "PUMP:OFF"
    },
    "moisture": {
        "measure": "SOIL:READ",
        "status": "SOIL:READ",
        "value": "SOIL:READ",
        "level": "SOIL:READ"
    }
}

# ===== GLOBAL DEĞİŞKENLER =====
transcription_queue = queue.Queue()  # Metne çevrilecek ses verileri
stop_event = threading.Event()
connected = False
current_esp32_ip = None
last_packet_number = None
packet_loss = 0
total_packets = 0
recording_buffer = bytearray()  # Metne çevrilecek ses verilerini toplamak için
transcription_results = []  # Metne çevrilen sonuçları saklamak için
is_listening_for_command = False  # Wake word sonrası aktif dinleme modu
wake_word_buffer = bytearray()  # Wake word tespiti için ses tamponu
command_start_time = None  # Komut dinleme başlangıç zamanı
command_buffer = bytearray()  # Komut dinleme için ses tamponu
soil_moisture = 0  # Toprak nem değeri (0-100 aralığında)
last_moisture_update = 0  # Son nem güncelleme zamanı
auto_pump_enabled = True  # Otomatik pompa kontrolü açık/kapalı
last_auto_pump_action = 0  # Son otomatik pompa işlemi zamanı
auto_pump_notification_sent = False  # Otomatik pompa bildirimi gönderildi mi
web_server_running = False  # Web sunucusu çalışıyor mu?
pump_status = False  # Pompa durumu (açık/kapalı)
web_notification_check_interval = 2  # Web bildirimlerini kontrol etme aralığı (saniye)
WEB_DATA_DIR = "web_data"  # Web verileri için dizin
WEB_NOTIFICATION_FILE = os.path.join(WEB_DATA_DIR, "web_notification.json")  # Web bildirimleri için dosya

# Pygame başlat
pygame.init()
pygame.mixer.init()

def udp_receiver(status_var, ip_var):
    """UDP üzerinden ses verilerini alır"""
    global connected, current_esp32_ip, last_packet_number, packet_loss, total_packets, recording_buffer
    global is_listening_for_command, wake_word_buffer, command_start_time, command_buffer
    global soil_moisture, last_moisture_update, auto_pump_notification_sent, pump_status
    
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    wake_word_start_time = time.time()
    
    try:
        sock.bind(("0.0.0.0", UDP_PORT))
        sock.settimeout(1.0)
        
        print(f"UDP dinleniyor: 0.0.0.0:{UDP_PORT}")
        
        while not stop_event.is_set():
            try:
                data, addr = sock.recvfrom(4096)
                
                if not connected or current_esp32_ip != addr[0]:
                    current_esp32_ip = addr[0]
                    connected = True
                    status_var.set("Bağlı")
                    ip_var.set(addr[0])
                    print(f"ESP32 bağlandı: {addr[0]}")
                    
                    # ESP32 IP adresini web uygulamasına da bildir
                    try:
                        import moisture_web_app
                        moisture_web_app.set_esp32_ip(addr[0])
                    except:
                        pass
                
                # Kontrol mesajlarını işle
                if len(data) < 20:
                    try:
                        message = data.decode('utf-8', errors='ignore')
                        print(f"ESP32'den mesaj ({addr[0]}): {message}")
                        
                        # Nem sensörü değeri kontrolü
                        if message.startswith("SOIL:"):
                            try:
                                # SOIL:75 gibi bir format bekleniyor
                                soil_moisture = int(message.split(":")[1])
                                last_moisture_update = time.time()
                                print(f"Toprak nemi güncellendi: %{soil_moisture}")
                                
                                # Web uygulamasını güncelle
                                update_moisture(soil_moisture)
                                
                                # Otomatik pompa kontrolü
                                check_auto_pump_control()
                                
                                # Nem değeri güncellendikten sonra bildirim bayrağını sıfırla
                                auto_pump_notification_sent = False
                            except:
                                print("Nem değeri ayrıştırılamadı")
                                
                        # Pompa durum değişiklikleri
                        elif message.startswith("PUMP:"):
                            # PUMP:ON veya PUMP:OFF formatı bekleniyor
                            status = message.endswith("ON")
                            update_pump_status(status)
                            print(f"Pompa durumu güncellendi: {'Açık' if status else 'Kapalı'}")
                                
                        if "CONFIG:" in message:
                            parts = message.split(':')[1].split(',')
                            print("Ses konfigürasyonu:")
                            for part in parts:
                                print(f"  {part}")
                        continue
                    except:
                        pass
                
                # Ses verisi işleme
                if len(data) > 4:
                    packet_number = (data[0] << 24) | (data[1] << 16) | (data[2] << 8) | data[3]
                    
                    if last_packet_number is not None and packet_number != last_packet_number + 1:
                        loss = packet_number - last_packet_number - 1
                        packet_loss += loss
                    
                    last_packet_number = packet_number
                    total_packets += 1
                    
                    # Ses verisini (4. byte'dan sonrası) al
                    audio_data = data[4:]
                    
                    if is_listening_for_command:
                        # Aktif dinleme modundayız (wake word tespit edildi)
                        command_buffer.extend(audio_data)
                        
                        # Komut dinleme süresini kontrol et
                        current_time = time.time()
                        if current_time - command_start_time >= TRANSCRIPTION_THRESHOLD:
                            # Süre doldu, komutu işle
                            if len(command_buffer) > 0:
                                transcription_queue.put(command_buffer.copy())
                                command_buffer = bytearray()  # Tamponu temizle
                            
                            # Dinleme modunu kapat
                            is_listening_for_command = False
                    else:
                        # Wake word dinleme modundayız
                        wake_word_buffer.extend(audio_data)
                        
                        current_time = time.time()
                        if current_time - wake_word_start_time >= WAKE_WORD_THRESHOLD:
                            # Wake word tespiti için ses verisini işle
                            if len(wake_word_buffer) > 0:
                                # Wake word tespiti için ses verisini transcription kuyruğuna ekle
                                # Özel bir işaret ekleyerek bunun wake word tespiti için olduğunu belirt
                                wake_data = (wake_word_buffer.copy(), "wake_word_check")
                                transcription_queue.put(wake_data)
                                wake_word_buffer = bytearray()  # Tamponu temizle
                            
                            # Yeni dinleme periyodu başlat
                            wake_word_start_time = current_time
            
            except socket.timeout:
                continue
            except Exception as e:
                print(f"UDP alıcı hatası: {e}")
                time.sleep(0.1)
    
    except Exception as e:
        print(f"UDP soketi oluşturma hatası: {e}")
        messagebox.showerror("Hata", f"UDP soketi oluşturma hatası: {e}")
    finally:
        print("UDP alıcı durduruldu")
        sock.close()

def google_speech_to_text_worker(text_area, status_indicator):
    """Google Speech-to-Text API ile ses verilerini metne çeviren worker thread"""
    global transcription_results, is_listening_for_command, command_start_time
    
    print("Google Speech-to-Text worker başlatıldı")
    
    # Google Cloud kimlik bilgilerini yükle
    try:
        credentials = service_account.Credentials.from_service_account_file(CREDENTIALS_FILE)
        client = speech.SpeechClient(credentials=credentials)
        print("Google Cloud kimlik bilgileri başarıyla yüklendi")
    except Exception as e:
        error_msg = f"Google Cloud kimlik bilgileri yüklenemedi: {e}"
        print(error_msg)
        messagebox.showerror("API Hatası", error_msg)
        return
    
    while not stop_event.is_set():
        try:
            # Transcription kuyruğundan ses verisi al
            audio_data = transcription_queue.get(block=True, timeout=1.0)
            
            # Otomatik pompa bildirimi kontrolü
            if isinstance(audio_data, tuple) and audio_data[0] == "AUTO_PUMP_NOTIFICATION":
                # Özel bildirim mesajını process_detected_command'a ilet
                process_detected_command(audio_data, text_area)
                continue
            
            # Eğer bu bir wake word kontrolüyse
            if isinstance(audio_data, tuple) and audio_data[1] == "wake_word_check":
                audio_data = audio_data[0]  # Gerçek ses verisini al
                
                # Wake word tespiti için metne çevir
                transcript = transcribe_audio_data(client, audio_data)
                
                if transcript:
                    transcript_lower = transcript.lower()
                    # Wake word'lerden biri var mı kontrol et
                    for wake_word in WAKE_WORDS:
                        if wake_word in transcript_lower:
                            # Wake word tespit edildi!
                            is_listening_for_command = True
                            command_start_time = time.time()
                            
                            # Wake word tespitini bildirin
                            text_area.config(state=tk.NORMAL)
                            text_area.insert(tk.END, f"\n[Uyanma Kelimesi Algılandı]: {wake_word}\n")
                            text_area.insert(tk.END, "Dinleniyor...\n")
                            text_area.see(tk.END)
                            text_area.config(state=tk.DISABLED)
                            
                            # Durum bilgisini güncelle
                            status_indicator.config(text="Durum: Aktif Dinleme", fg="green")
                            
                            # Kullanıcıya sesli geri bildirim ver
                            play_notification_sound("wake")
                            break
            
            # Normal komut dinleme
            elif not isinstance(audio_data, tuple) and len(audio_data) > 0:
                # Komut metne çevir
                transcript = transcribe_audio_data(client, audio_data)
                
                if transcript:
                    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                    
                    text_area.config(state=tk.NORMAL)
                    text_area.insert(tk.END, f"\n[{timestamp}] {transcript}\n\n")
                    text_area.see(tk.END)
                    text_area.config(state=tk.DISABLED)
                    
                    # Sonucu sakla
                    transcription_results.append({
                        "timestamp": timestamp,
                        "text": transcript
                    })
                    
                    # Sonuçları dosyaya kaydet
                    save_transcription_results()
                    
                    # Durum bilgisini güncelle
                    status_indicator.config(text="Durum: Bekleniyor", fg="blue")
                    
                    # Algılanan komut için bottan yanıt al
                    process_detected_command(transcript, text_area)
                    
                else:
                    text_area.config(state=tk.NORMAL)
                    text_area.insert(tk.END, "Metne çevrilebilir ses bulunamadı.\n")
                    text_area.see(tk.END)
                    text_area.config(state=tk.DISABLED)
                    
                    # Durum bilgisini güncelle
                    status_indicator.config(text="Durum: Bekleniyor", fg="blue")
        
        except queue.Empty:
            continue
        except Exception as e:
            print(f"Transcription worker hatası: {e}")
            time.sleep(0.5)

def transcribe_audio_data(client, audio_data):
    """Ses verisini metne çevirir"""
    if len(audio_data) == 0:
        return None
    
    try:
        # Ses verisini geçici WAV dosyasına kaydet
        temp_filename = f"temp_audio_{time.time()}.wav"
        
        with wave.open(temp_filename, 'wb') as wav_file:
            wav_file.setnchannels(CHANNELS)
            wav_file.setsampwidth(2)  # 16-bit = 2 byte
            wav_file.setframerate(SAMPLE_RATE)
            wav_file.writeframes(audio_data)
        
        # Google Speech API ile metne çevir
        with io.open(temp_filename, "rb") as audio_file:
            content = audio_file.read()
        
        audio = speech.RecognitionAudio(content=content)
        config = speech.RecognitionConfig(
            encoding=speech.RecognitionConfig.AudioEncoding.LINEAR16,
            sample_rate_hertz=SAMPLE_RATE,
            language_code="en-US",  # Türkçe için
            enable_automatic_punctuation=True,
            model="default"
        )
        
        # API'ye gönderme işlemi
        response = client.recognize(config=config, audio=audio)
        
        # Sonuçları işle
        transcript = ""
        
        for result in response.results:
            transcript += result.alternatives[0].transcript
        
        # Geçici dosyayı sil
        try:
            os.remove(temp_filename)
        except:
            pass
            
        return transcript.strip()
    except Exception as e:
        print(f"Transcribe hatası: {e}")
        try:
            os.remove(temp_filename)
        except:
            pass
        return None

def play_notification_sound(sound_type="wake"):
    """Bildirim sesi çalar"""
    try:
        # Ses dosyası yolları
        sound_dir = "notification_sounds"  # Göreceli yol kullan
        sound_file = os.path.join(sound_dir, f"{sound_type}.wav")
        
        if os.path.exists(sound_file):
            # ESP32'ye gönder
            if current_esp32_ip:
                try:
                    from yenisi import send_wav
                    # Ses dosyasını ESP32 formatına dönüştür
                    from pydub import AudioSegment
                    sound = AudioSegment.from_wav(sound_file)
                    
                    # ESP32 formatına dönüştür
                    sound = sound.set_frame_rate(44100)  # 44.1 kHz
                    sound = sound.set_channels(2)        # Stereo
                    sound = sound.set_sample_width(2)    # 16-bit
                    
                    # Geçici dosya oluştur
                    temp_file = os.path.join(sound_dir, f"temp_{sound_type}.wav")
                    sound.export(temp_file, format="wav")
                    
                    # ESP32'ye gönder
                    send_wav(temp_file, current_esp32_ip, 0.8)
                    print(f"Bildirim sesi ESP32'ye gönderildi: {sound_type}")
                    
                    # Geçici dosyayı sil
                    try:
                        os.remove(temp_file)
                    except:
                        pass
                        
                except ImportError:
                    print("yenisi.py modülü bulunamadı")
                except Exception as e:
                    print(f"ESP32'ye ses gönderme hatası: {e}")
                    # Hata durumunda yerel çalma
                    pygame.mixer.Channel(1).play(pygame.mixer.Sound(sound_file))
            else:
                # ESP32 bağlı değilse yerel çal
                pygame.mixer.Channel(1).play(pygame.mixer.Sound(sound_file))
        else:
            print(f"Ses dosyası bulunamadı: {sound_file}")
            # Basit bip sesi oluştur
            if sound_type == "pump_on":
                frequency = 660  # E5 nota
                winsound.Beep(frequency, 150)
                time.sleep(0.05)
                winsound.Beep(frequency, 150)
            elif sound_type == "pump_off":
                frequency = 330  # E4 nota
                winsound.Beep(frequency, 150)
                time.sleep(0.05)
                winsound.Beep(frequency, 150)
            else:
                frequency = 440  # A4 nota
                duration = 200  # milisaniye
                winsound.Beep(frequency, duration)
    except Exception as e:
        print(f"Bildirim sesi hatası: {e}")
        # Basit bip sesi oluştur (hata durumunda)
        try:
            if sound_type == "pump_on":
                frequency = 660  # E5 nota
                winsound.Beep(frequency, 150)
                time.sleep(0.05)
                winsound.Beep(frequency, 150)
            elif sound_type == "pump_off":
                frequency = 330  # E4 nota
                winsound.Beep(frequency, 150)
                time.sleep(0.05)
                winsound.Beep(frequency, 150)
            else:
                frequency = 440  # A4 nota
                duration = 200  # milisaniye
                winsound.Beep(frequency, duration)
        except:
            pass

def process_detected_command(transcript, text_area):
    """Algılanan komutu işler ve bottan yanıt alır"""
    global transcription_results, soil_moisture
    
    chat_text_area = text_area  # Bu örnekte aynı metin alanını kullanıyoruz
    speak_response = True  # Sesli yanıt varsayılan olarak açık
    process_commands = True  # Komut işleme varsayılan olarak açık
    
    # Eğer bu otomatik pompa bildirimi ise
    if isinstance(transcript, tuple) and transcript[0] == "AUTO_PUMP_NOTIFICATION":
        moisture_level = transcript[1]
        notification_text = f"Toprak nemi çok düşük (%{moisture_level}). Pompa otomatik olarak açıldı!"
        
        # Bildirim mesajını göster
        text_area.config(state=tk.NORMAL)
        text_area.insert(tk.END, f"\n[OTOMATİK POMPA]: {notification_text}\n")
        text_area.see(tk.END)
        text_area.config(state=tk.DISABLED)
        
        # Chatbot'tan yanıt al - otomatik pompa yanıtı için özel prompt
        auto_pump_prompt = f"Toprak nemi %{moisture_level} seviyesine düştü ve pompa otomatik olarak açıldı. Lütfen kullanıcıya bilgi ver."
        send_to_ollama(auto_pump_prompt, chat_text_area, speak_response=True, process_commands=False, is_system_prompt=True)
        return
    
    # Eğer bu web arayüzünden gelen bir bildirim ise
    elif isinstance(transcript, tuple) and transcript[0] == "WEB_NOTIFICATION":
        action = transcript[1]
        notification_text = f"Pompa web arayüzünden manuel olarak {'açıldı' if action == 'on' else 'kapatıldı'}!"
        
        print(f"Web bildirimi işleniyor: {action}")
        
        # Bildirim mesajını göster
        text_area.config(state=tk.NORMAL)
        text_area.insert(tk.END, f"\n[WEB ARAYÜZÜ]: {notification_text}\n")
        text_area.see(tk.END)
        text_area.config(state=tk.DISABLED)
        
        # Chatbot yanıtını doğrudan hazırla
        web_response = "Manual pump activated from web." if action == "on" else "Manual pump stopped from web."
        
        # Yanıtı göster
        text_area.config(state=tk.NORMAL)
        text_area.insert(tk.END, f"\n[Bot]: {web_response}\n\n")
        text_area.see(tk.END)
        text_area.config(state=tk.DISABLED)
        
        # Özel pompa sesi çal (text-to-speech yerine)
        if action == 'on':
            print("Web pompa açıldı bildirimi çalınıyor")
            play_notification_sound("pump_on")
        else:
            print("Web pompa kapatıldı bildirimi çalınıyor")
            play_notification_sound("pump_off")
        
        # Ayrıca kuyruğa da ekle (ana işleme için)
        transcription_queue.put(("WEB_NOTIFICATION", action))
        print(f"Web bildirimi kuyruğa eklendi: ('WEB_NOTIFICATION', '{action}')")
        
        # Bildirimi işledikten sonra dosyayı sil veya taşı
        try:
            # Yedekle ve temizle
            backup_dir = os.path.join(WEB_DATA_DIR, "processed")
            if not os.path.exists(backup_dir):
                os.makedirs(backup_dir)
            
            # Yeni bir dosya adı oluştur
            backup_file = os.path.join(backup_dir, f"web_notification_{int(time.time())}.json")
            
            # Dosyayı yedekleme klasörüne taşı
            import shutil
            shutil.copy(WEB_NOTIFICATION_FILE, backup_file)
            
            # Orijinal dosyayı sil (tercihe bağlı)
            os.remove(WEB_NOTIFICATION_FILE)
        except Exception as e:
            print(f"Bildirim dosyası yedeklenirken hata: {e}")
        return
        
    # Eğer bu bir otomatik bildirimse (transcription_results'ta son öğe notification işaretliyse)
    notification = False
    if transcription_results and len(transcription_results) > 0:
        last_result = transcription_results[-1]
        if "notification" in last_result and last_result["notification"]:
            notification = True
            # Bildirim mesajını göster
            text_area.config(state=tk.NORMAL)
            text_area.insert(tk.END, f"\n[OTOMATİK POMPA]: {last_result['text']}\n")
            text_area.see(tk.END)
            text_area.config(state=tk.DISABLED)
    
    # Normal transkripsiyon işleme
    if not notification:
        # Önce API'ye gönder, yanıt al ve seslendir
        response = send_to_ollama(transcript, chat_text_area, speak_response, False)  # process_commands=False olarak ayarlandı
        
        # Sesli yanıttan sonra komutu işle
        if response and process_commands:
            # Komutları analiz et
            commands = analyze_text_for_commands(transcript.lower())
            if commands:
                # Yanıttan sonra komutu işle
                process_bot_response(transcript, text_area)

def send_to_ollama(text, response_text_area, speak_response=True, process_commands=True, is_system_prompt=False):
    """Metni Ollama API'sine gönderir ve cevabı alır"""
    global CHAT_CONTEXT, soil_moisture, last_moisture_update, auto_pump_enabled
    
    if not text.strip():
        return
    
    # Algılanan komutları kontrol et (burada işlemiyoruz, yanıt için kullanacağız)
    commands = analyze_text_for_commands(text.lower())
    
    # Eğer nem ölçümü isteği varsa, önce ölçüm yap
    if any(cmd.startswith("SOIL:") for cmd in commands):
        # Nem sensörüne oku komutu gönder
        send_command_to_esp32("SOIL:READ")
        time.sleep(0.2)  # Daha kısa bekleme süresi
    
    # Eğer bu sistem tarafından oluşturulan bir prompt ise (otomatik/web bildirimi)
    if is_system_prompt:
        # Web bildirimlerini doğrudan işle - API çağrısı yapmadan
        if "web" in text.lower():
            if "açıldı" in text.lower() or "on" in text.lower():
                web_response = "Manual pump activated from web."
            else:
                web_response = "Manual pump stopped from web."
                
            # Yanıtı göster
            response_text_area.config(state=tk.NORMAL)
            response_text_area.insert(tk.END, f"\n[Bot]: {web_response}\n\n")
            response_text_area.see(tk.END)
            response_text_area.config(state=tk.DISABLED)
            
            # Eğer sesli yanıt isteniyorsa
            if speak_response:
                text_to_speech(web_response)
                
            return web_response
            
        # Otomatik pompa bildirimleri için hızlı yanıt
        elif "otomatik" in text.lower() or "automatic" in text.lower():
            auto_response = "Moisture low. Watering started."
            
            # Yanıtı göster
            response_text_area.config(state=tk.NORMAL)
            response_text_area.insert(tk.END, f"\n[Bot]: {auto_response}\n\n")
            response_text_area.see(tk.END)
            response_text_area.config(state=tk.DISABLED)
            
            # Eğer sesli yanıt isteniyorsa
            if speak_response:
                text_to_speech(auto_response)
                
            return auto_response
    
    # Soru/komut analizi için text'i küçük harfe çevir
    text_lower = text.lower()
    
    # Prompt oluşturma
    # Pompa ve nem ile ilgili komutları kontrol et
    is_pump_command = "pump" in text_lower or "pompa" in text_lower or any("pump" in cmd.lower() for cmd in commands)
    is_moisture_command = "moisture" in text_lower or "nem" in text_lower or "soil" in text_lower or "toprak" in text_lower or any("soil" in cmd.lower() for cmd in commands)
    
    # Sulama tavsiyesi sorguları için kontrol
    is_watering_advice = "should i water" in text_lower or "need to water" in text_lower or "watering needed" in text_lower or "sulama" in text_lower
    
    # Sistem promptları için optimize edilmiş yanıtlar
    if is_system_prompt:
        prompt_text = f"System needs a concise response about moisture level {soil_moisture}% or pump status. Max 6 words."
    
    # Sulama tavsiyesi sorguları için yanıt
    elif is_watering_advice:
        if soil_moisture < 30:
            prompt_text = f"MUST USE EXACTLY THIS RESPONSE, NO CHANGES: Moisture {soil_moisture}%. Yes, water now."
        elif soil_moisture < 50:
            prompt_text = f"MUST USE EXACTLY THIS RESPONSE, NO CHANGES: Moisture {soil_moisture}%. Light watering ok."
        else:
            prompt_text = f"MUST USE EXACTLY THIS RESPONSE, NO CHANGES: Moisture {soil_moisture}%. No water needed."
    
    # Pompa ve nem komutları için kısa yanıtlar
    elif is_pump_command or is_moisture_command:
        if is_moisture_command:
            prompt_text = f"Answer with current soil moisture percentage. Current value is: {soil_moisture}%. Example answer: 'Soil moisture is {soil_moisture}%.' Be brief."
        else:
            # Pompa komutları için sabit yanıtlar
            if "on" in text_lower or "start" in text_lower or "açık" in text_lower or "başla" in text_lower:
                prompt_text = "YOUR RESPONSE MUST BE EXACTLY THESE TWO WORDS AND NOTHING ELSE: Pump activated. STOP"
            elif "off" in text_lower or "stop" in text_lower or "kapalı" in text_lower or "dur" in text_lower:
                prompt_text = "YOUR RESPONSE MUST BE EXACTLY THESE TWO WORDS AND NOTHING ELSE: Pump stopped. STOP"
            else:
                prompt_text = "Answer in exactly 2-3 words, be extremely concise: Brief status about pump control."
    
    # Genel konuşma ve sorular için daha kapsamlı yanıtlar
    else:
        # Sorular için
        if any(pattern in text_lower for pattern in ["what", "who", "how", "why", "when", "where", "can you", "could you", "tell me"]):
            prompt_text = f"You are a smart assistant for a plant watering system. Answer this question: {text}. Keep it under 15 words."
        # Genel konuşma için
        else:
            prompt_text = f"You are a smart assistant for a plant watering system. Respond to: {text}. Keep it under 15 words."
    
    # Hangi modeli kullanacağımızı belirle - pompa/nem için hızlı model, diğer durumlar için standart model
    model = OLLAMA_FAST_MODEL if (is_pump_command or is_moisture_command) else OLLAMA_MODEL
    
    # API isteğini yapılandır
    data = {
        "model": model,
        "prompt": prompt_text,
        "stream": False,
        "options": {
            "temperature": TEMPERATURE,
            "num_predict": MAX_TOKENS
        }
    }
    
    try:
        response_text_area.config(state=tk.NORMAL)
        response_text_area.insert(tk.END, f"\n[Bottan Yanıt Alınıyor...]\n")
        response_text_area.see(tk.END)
        response_text_area.config(state=tk.DISABLED)
        
        # API isteği gönder - timeout ekle
        response = requests.post(OLLAMA_API_URL, json=data, timeout=15)
        
        if response.status_code == 200:
            result = response.json()
            bot_response = result.get("response", "Yanıt alınamadı.")
            
            # Yanıtı temizle ve işle
            bot_response = process_bot_output(bot_response, is_system_prompt)
            
            # Yanıtı göster
            response_text_area.config(state=tk.NORMAL)
            response_text_area.insert(tk.END, f"\n[Bot]: {bot_response}\n\n")
            response_text_area.see(tk.END)
            response_text_area.config(state=tk.DISABLED)
            
            # Eğer sesli yanıt isteniyorsa, Text-to-Speech ile yanıtı sese çevir
            if speak_response:
                print(f"Text-to-speech çağrılıyor: '{bot_response}'")
                try:
                    output_file = text_to_speech(bot_response)
                    print(f"Text-to-speech dosyası oluşturuldu: {output_file}")
                except Exception as e:
                    print(f"Text-to-speech hatası: {e}")
                
            return bot_response
        else:
            # API hatası durumunda basit ve hızlı yanıt ver
            error_msg = f"API Error: {response.status_code}"
            response_text_area.config(state=tk.NORMAL)
            response_text_area.insert(tk.END, f"\n[Hata]: {error_msg}\n")
            response_text_area.see(tk.END)
            response_text_area.config(state=tk.DISABLED)
            return None
    
    except Exception as e:
        # Hata durumunda basit yanıt
        error_msg = f"API Error"
        print(f"Ollama API hatası: {e}")
        response_text_area.config(state=tk.NORMAL)
        response_text_area.insert(tk.END, f"\n[Hata]: {error_msg}\n")
        response_text_area.see(tk.END)
        response_text_area.config(state=tk.DISABLED)
        return None

def process_bot_output(response, is_system_prompt):
    """Bottan gelen yanıtı işle ve temizle"""
    # Yanıtı satırlara ayır ve ilk anlamlı satırı al
    if is_system_prompt:
        # Web bildirimi için özel işleme - bu şekilde her zaman doğru yanıt verilecek
        if "web" in response.lower() or "manual pump" in response.lower():
            if "on" in response.lower() or "activate" in response.lower() or "start" in response.lower():
                print("Web bildirim yanıtı alındı (ON): " + response.strip())
                return "Manual pump activated from web."
            elif "off" in response.lower() or "deactivate" in response.lower() or "stop" in response.lower():
                print("Web bildirim yanıtı alındı (OFF): " + response.strip())
                return "Manual pump stopped from web."
                
        # Otomatik pompa bildirimi
        if "otomatik" in response.lower() or "automatic" in response.lower() or "low moisture" in response.lower():
            return "Moisture low. Watering started."
        
        # Diğer yanıtların işlenmesi
        lines = response.strip().split('\n')
        for line in lines:
            # Boş olmayan ilk satırı bul
            if line.strip():
                # Çok uzunsa kırp
                if len(line) > 60:
                    # Noktalama işaretlerinden birinde kes
                    for i in [40, 50, 60]:
                        if i < len(line):
                            pos = line.rfind('.', 0, i)
                            if pos > 0:
                                return line[:pos+1]
                    # Uygun noktalama bulunamazsa direkt kes
                    return line[:60] + "..."
                return line
        # Hiç uygun satır bulunamazsa default değer
        return "Pump activated due to low moisture."
    else:
        # Normal yanıtlarda fazla boşlukları temizle
        return response.strip()

def create_gui():
    """GUI arayüzünü oluşturur"""
    # Ana pencere
    root = tk.Tk()
    root.title("ESP32-S3 Wi-Fi Mikrofon Alıcısı - Sürekli Dinleme Modu")
    root.geometry("1000x700")  # Daha büyük pencere
    
    # Uygulama açıklaması
    header_frame = ttk.Frame(root)
    header_frame.pack(fill=tk.X, padx=10, pady=5)
    
    title_label = ttk.Label(
        header_frame, 
        text="ESP32-S3 Wi-Fi Mikrofon Alıcısı - Sürekli Dinleme Modu", 
        font=("Arial", 14, "bold")
    )
    title_label.pack(side=tk.TOP, pady=5)
    
    # Ana içerik için PanedWindow
    main_paned = ttk.PanedWindow(root, orient=tk.HORIZONTAL)
    main_paned.pack(fill=tk.BOTH, expand=True, padx=10, pady=5)
    
    # Sol panel - transkripsiyonlar için
    left_frame = ttk.Frame(main_paned)
    main_paned.add(left_frame, weight=1)
    
    # Ağ bilgileri
    info_frame = ttk.LabelFrame(left_frame, text="Ağ Bilgileri")
    info_frame.pack(fill=tk.X, padx=5, pady=5)
    
    local_ip = get_local_ip()
    
    ip_label = ttk.Label(info_frame, text=f"Bilgisayar IP: {local_ip}")
    ip_label.grid(row=0, column=0, padx=5, pady=5, sticky="w")
    
    port_label = ttk.Label(info_frame, text=f"UDP Port: {UDP_PORT}")
    port_label.grid(row=0, column=1, padx=5, pady=5, sticky="w")
    
    # Web arayüzü bilgisi
    web_label = ttk.Label(info_frame, text=f"Web Arayüzü: http://{local_ip}:5000")
    web_label.grid(row=0, column=2, padx=5, pady=5, sticky="w")
    
    # ESP32 bağlantı durumu
    status_var = tk.StringVar(value="Bekleniyor")
    ip_var = tk.StringVar(value="---")
    
    connection_frame = ttk.LabelFrame(left_frame, text="ESP32 Bağlantısı")
    connection_frame.pack(fill=tk.X, padx=5, pady=5)
    
    status_label = ttk.Label(connection_frame, text="Durum:")
    status_label.grid(row=0, column=0, padx=5, pady=5, sticky="w")
    
    status_value = ttk.Label(connection_frame, textvariable=status_var)
    status_value.grid(row=0, column=1, padx=5, pady=5, sticky="w")
    
    ip_label = ttk.Label(connection_frame, text="ESP32 IP:")
    ip_label.grid(row=0, column=2, padx=5, pady=5, sticky="w")
    
    ip_value = ttk.Label(connection_frame, textvariable=ip_var)
    ip_value.grid(row=0, column=3, padx=5, pady=5, sticky="w")
    
    # Otomatik pompa kontrolü için ayar
    auto_pump_frame = ttk.LabelFrame(left_frame, text="Otomatik Pompa Kontrolü")
    auto_pump_frame.pack(fill=tk.X, padx=5, pady=5)
    
    auto_pump_var = tk.BooleanVar(value=True)  # Varsayılan olarak açık
    
    def auto_pump_toggle():
        global auto_pump_enabled
        auto_pump_enabled = auto_pump_var.get()
        print(f"Otomatik pompa kontrolü: {'Açık' if auto_pump_enabled else 'Kapalı'}")
    
    auto_pump_check = ttk.Checkbutton(
        auto_pump_frame, 
        text="Nem %30'un altına düştüğünde pompayı otomatik çalıştır", 
        variable=auto_pump_var,
        command=auto_pump_toggle
    )
    auto_pump_check.grid(row=0, column=0, padx=5, pady=5, sticky="w")
    
    # Web sunucusu kontrol düğmesi
    def toggle_web_server():
        global web_server_running
        if web_server_running:
            web_server_btn.config(text="Web Arayüzünü Başlat")
            web_status_label.config(text="Durum: Durduruldu", foreground="red")
            # Web sunucusu durdurma kodu buraya eklenecek (bu örnekte yapılmıyor)
            # Web sunucusu bir thread olarak çalıştığı için gerçekten durdurulamaz
            # Bu nedenle sadece UI güncelliyoruz
            web_server_running = False
        else:
            web_server_running = True
            web_server_btn.config(text="Web Arayüzü Çalışıyor")
            web_status_label.config(text="Durum: Çalışıyor", foreground="green")
            # Web sunucusunu başlat
            start_web_server_thread()
            # Web bildirimlerini kontrol etmeye başla
            start_web_notification_checker(text_area)
    
    web_frame = ttk.LabelFrame(left_frame, text="Web Arayüzü")
    web_frame.pack(fill=tk.X, padx=5, pady=5)
    
    web_server_btn = ttk.Button(
        web_frame,
        text="Web Arayüzünü Başlat",
        command=toggle_web_server
    )
    web_server_btn.grid(row=0, column=0, padx=5, pady=5, sticky="w")
    
    web_status_label = ttk.Label(
        web_frame,
        text="Durum: Durduruldu",
        foreground="red"
    )
    web_status_label.grid(row=0, column=1, padx=5, pady=5, sticky="w")
    
    # İstatistikler etiketi
    stats_frame = ttk.Frame(left_frame)
    stats_frame.pack(fill=tk.X, padx=5, pady=5)
    
    stats_label = ttk.Label(stats_frame, text="Durum: Bekleniyor  |  Paket Kaybı: %0.0  |  Transkript: 0")
    stats_label.pack(side=tk.LEFT, padx=5)
    
    # Dinleme durumu
    listening_frame = ttk.LabelFrame(left_frame, text="Dinleme Durumu")
    listening_frame.pack(fill=tk.X, padx=5, pady=5)
    
    # Durum göstergesi
    status_indicator = tk.Label(listening_frame, text="Durum: Bekleniyor", fg="blue")
    status_indicator.grid(row=0, column=0, padx=5, pady=5, sticky="w")
    
    # Wake words bilgisi
    wake_words_label = ttk.Label(listening_frame, text=f"Uyanma Kelimeleri: {', '.join(WAKE_WORDS)}")
    wake_words_label.grid(row=0, column=1, padx=5, pady=5, sticky="e")
    
    # Transkripsiyon sonuçları
    text_frame = ttk.LabelFrame(left_frame, text="Transkripsiyon Sonuçları")
    text_frame.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
    
    text_area = scrolledtext.ScrolledText(text_frame, wrap=tk.WORD, state=tk.DISABLED)
    text_area.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
    
    # Program durumu bilgisini ekleyin
    text_area.config(state=tk.NORMAL)
    text_area.insert(tk.END, "Program hazır. Sürekli dinleme modunda.\n")
    text_area.insert(tk.END, f"Aşağıdaki uyanma kelimelerinden birini söyleyin: {', '.join(WAKE_WORDS)}\n")
    text_area.insert(tk.END, "Uyanma kelimesi algılandığında, komutunuzu dinlemeye başlayacaktır.\n\n")
    text_area.insert(tk.END, "Web arayüzü http://" + local_ip + ":5000 adresinden erişilebilir.\n\n")
    text_area.config(state=tk.DISABLED)
    
    # Durum çubuğu
    statusbar = ttk.Label(root, text="Hazır", relief=tk.SUNKEN, anchor=tk.W)
    statusbar.pack(side=tk.BOTTOM, fill=tk.X)
    
    # Pompa testi butonu
    pump_test_btn = ttk.Button(left_frame, text="Pompa Testi (3 sn)", command=pump_test)
    pump_test_btn.pack(padx=5, pady=5)
    
    # Uygulamayı başlat
    if check_credentials():
        # UDP thread'i
        udp_thread = threading.Thread(
            target=udp_receiver,
            args=(status_var, ip_var),
            daemon=True
        )
        udp_thread.start()
        
        # Speech-to-Text thread'i
        transcription_thread = threading.Thread(
            target=google_speech_to_text_worker,
            args=(text_area, status_indicator),
            daemon=True
        )
        transcription_thread.start()
        
        # İstatistik güncelleme thread'i
        stats_thread = threading.Thread(
            target=update_stats,
            args=(stats_label,),
            daemon=True
        )
        stats_thread.start()
    else:
        messagebox.showerror(
            "Kimlik Hatası", 
            "Google Cloud kimlik bilgileri belirtilmedi. Program kapanacak."
        )
        root.destroy()
        return
    
    # Uygulama kapatıldığında işlemleri temizle
    def on_closing():
        global stop_event
        stop_event.set()
        root.destroy()
    
    root.protocol("WM_DELETE_WINDOW", on_closing)
    
    # GUI ana döngüsünü başlat
    root.mainloop()

# Gerekli bildirim sesleri oluştur
def create_notification_sounds():
    """Bildirim seslerini oluşturur"""
    sound_dir = "notification_sounds"
    if not os.path.exists(sound_dir):
        os.makedirs(sound_dir)
    
    # Uyanma sesi - daha uzun bip
    try:
        if not os.path.exists(os.path.join(sound_dir, "wake.wav")):
            # Ses oluşturma kodu burada olacak
            # Bu örnekte sadece bir bip sesi kullanıyoruz
            frequency = 880  # A5 nota
            duration = 200   # milisaniye
            winsound.Beep(frequency, duration)
    except:
        pass
    
    # Komut algılama sesi - kısa bip
    try:
        if not os.path.exists(os.path.join(sound_dir, "command.wav")):
            # Ses oluşturma kodu burada olacak
            # Bu örnekte sadece bir bip sesi kullanıyoruz
            frequency = 440  # A4 nota
            duration = 100   # milisaniye
            winsound.Beep(frequency, duration)
    except:
        pass
    
    # Pompa açık bildirimi - özel bir ses
    try:
        if not os.path.exists(os.path.join(sound_dir, "pump_on.wav")):
            # Çift bip sesi - yüksek
            frequency = 660  # E5 nota
            duration = 150   # milisaniye
            winsound.Beep(frequency, duration)
            time.sleep(0.05)
            winsound.Beep(frequency, duration)
    except:
        pass
    
    # Pompa kapalı bildirimi - özel bir ses
    try:
        if not os.path.exists(os.path.join(sound_dir, "pump_off.wav")):
            # Çift bip sesi - düşük
            frequency = 330  # E4 nota (daha düşük)
            duration = 150   # milisaniye
            winsound.Beep(frequency, duration)
            time.sleep(0.05)
            winsound.Beep(frequency, duration)
    except:
        pass

def check_credentials():
    """Google Cloud kimlik bilgilerini kontrol eder"""
    global CREDENTIALS_FILE
    
    if not os.path.exists(CREDENTIALS_FILE):
        messagebox.showwarning(
            "Kimlik Bilgileri Eksik",
            f"Google Cloud kimlik bilgileri dosyası bulunamadı: {CREDENTIALS_FILE}\n\n"
            "Google Cloud Platform'dan bir servis hesabı anahtarı (JSON) oluşturmanız gerekiyor."
        )
        
        file_path = filedialog.askopenfilename(
            title="Google Cloud Kimlik Bilgileri Dosyasını Seçin",
            filetypes=[("JSON Dosyaları", "*.json"), ("Tüm Dosyalar", "*.*")]
        )
        
        if file_path:
            CREDENTIALS_FILE = file_path
            return True
        else:
            return False
    
    return True

def update_stats(stats_label):
    """İstatistik etiketini günceller"""
    global packet_loss, total_packets, transcription_results, connected, current_esp32_ip, is_listening_for_command
    global soil_moisture, last_moisture_update, auto_pump_enabled
    
    while not stop_event.is_set():
        loss_percent = 0
        if total_packets > 0:
            loss_percent = min(100, (packet_loss / (total_packets + packet_loss)) * 100)
        
        status = "Bağlı" if connected else "Bekleniyor"
        ip = current_esp32_ip if current_esp32_ip else "---"
        
        listening_text = " | Aktif Dinleme!" if is_listening_for_command else ""
        
        # Son 60 saniye içinde güncellendiyse nem değerini göster
        moisture_text = ""
        if last_moisture_update > 0 and time.time() - last_moisture_update < 60:
            moisture_text = f" | Toprak Nemi: %{soil_moisture}"
            
            # Kritik nem durumunda uyarı ekle
            if soil_moisture < 30:
                moisture_text += " (KRİTİK!)"
        
        # Otomatik pompa durum bilgisi
        auto_pump_text = " | Oto Pompa: Açık" if auto_pump_enabled else " | Oto Pompa: Kapalı"
        
        stats_text = (
            f"Durum: {status}  |  "
            f"Paket Kaybı: %{loss_percent:.1f}  |  "
            f"Transkript: {len(transcription_results)}{listening_text}{moisture_text}{auto_pump_text}"
        )
        
        stats_label.config(text=stats_text)
        
        # Otomatik pompa kontrolünü periyodik olarak yap
        check_auto_pump_control()
        
        time.sleep(1)

def save_transcription_results():
    """Metne çevrilen ses verilerini dosyaya kaydeder"""
    global transcription_results
    
    output_dir = "transcriptions"
    if not os.path.exists(output_dir):
        os.makedirs(output_dir)
    
    output_file = os.path.join(output_dir, f"transcriptions_{datetime.now().strftime('%Y-%m-%d')}.txt")
    
    try:
        with open(output_file, "w", encoding="utf-8") as f:
            for result in transcription_results:
                f.write(f"[{result['timestamp']}] {result['text']}\n\n")
        
        print(f"\nTranskripsiyon sonuçları kaydedildi: {output_file}")
    except Exception as e:
        print(f"Dosya kaydedilirken hata: {e}")

def text_to_speech(text, lang="en"):
    """Metni sese dönüştürür ve ESP32'ye gönderir"""
    global current_esp32_ip  # Global değişkeni kullan
    
    print(f"text_to_speech fonksiyonu çağrıldı: '{text}'")
    
    # Web bildirimleri için özel mesajlar
    is_web_notification = False
    web_message = ""
    if "manual pump activated" in text.lower() or "manual pump started" in text.lower():
        web_message = "Pump activated manually via web site"
        is_web_notification = True
    elif "manual pump stopped" in text.lower() or "manual pump deactivated" in text.lower():
        web_message = "Pump stopped manually via web site"
        is_web_notification = True
    
    # pyttsx3 ile ses oluştur
    if pyttsx3 is not None:
        try:
            engine = pyttsx3.init()
            
            # Ses ayarları
            engine.setProperty('rate', 125)    # Konuşma hızı
            engine.setProperty('volume', 0.9)  # Ses seviyesi
            
            # Çıktı dizini oluştur
            output_dir = "speech_output"
            if not os.path.exists(output_dir):
                os.makedirs(output_dir)
            
            # Benzersiz bir dosya adı oluştur
            timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
            temp_filename = os.path.join(output_dir, f"speech_{timestamp}_temp.wav")
            filename = os.path.join(output_dir, f"speech_{timestamp}.wav")
            
            print(f"pyttsx3 ile ses dosyası oluşturuluyor: {temp_filename}")
            
            # Web bildirimleri için özel mesajlar
            if is_web_notification:
                engine.save_to_file(web_message, temp_filename)
            else:
                engine.save_to_file(text, temp_filename)
            
            engine.runAndWait()
            print(f"Geçici ses dosyası oluşturuldu: {temp_filename}")
            
            # WAV dosyasını ESP32 formatına dönüştür
            try:
                from pydub import AudioSegment
                # Geçici WAV dosyasını yükle
                sound = AudioSegment.from_wav(temp_filename)
                
                # ESP32 formatına dönüştür
                sound = sound.set_frame_rate(44100)  # 44.1 kHz
                sound = sound.set_channels(2)        # Stereo
                sound = sound.set_sample_width(2)    # 16-bit
                
                # Dönüştürülmüş dosyayı kaydet
                sound.export(filename, format="wav")
                print(f"Dönüştürülmüş ses dosyası kaydedildi: {filename}")
                
                # Geçici dosyayı sil
                os.remove(temp_filename)
                
                # ESP32'ye gönder
                if current_esp32_ip:
                    try:
                        from yenisi import send_wav
                        send_wav(filename, current_esp32_ip, 0.8)  # 0.8 ses seviyesi
                        print("Ses verisi ESP32'ye gönderildi")
                    except ImportError:
                        print("yenisi.py modülü bulunamadı")
                    except Exception as e:
                        print(f"ESP32'ye ses gönderme hatası: {e}")
                
                return filename
                
            except Exception as e:
                print(f"WAV dönüştürme hatası: {e}")
                # Hata durumunda orijinal dosyayı kullan
                filename = temp_filename
            
        except Exception as e:
            print(f"pyttsx3 text-to-speech hatası: {e}")
    
    # pyttsx3 başarısız olursa gTTS dene
    if gTTS is not None:
        try:
            # Çıktı dizini oluştur
            output_dir = "speech_output"
            if not os.path.exists(output_dir):
                os.makedirs(output_dir)
            
            # Benzersiz bir dosya adı oluştur
            timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
            temp_filename = os.path.join(output_dir, f"speech_{timestamp}_temp.mp3")
            filename = os.path.join(output_dir, f"speech_{timestamp}.wav")
            
            print(f"gTTS ile ses dosyası oluşturuluyor: {temp_filename}")
            
            # gTTS ile metni sese dönüştür
            if is_web_notification:
                tts = gTTS(text=web_message, lang=lang, slow=False)
            else:
                tts = gTTS(text=text, lang=lang, slow=False)
                
            tts.save(temp_filename)
            print(f"Geçici MP3 dosyası oluşturuldu: {temp_filename}")
            
            # MP3'ü ESP32 formatına dönüştür
            try:
                from pydub import AudioSegment
                # MP3'ü yükle
                sound = AudioSegment.from_mp3(temp_filename)
                
                # ESP32 formatına dönüştür
                sound = sound.set_frame_rate(44100)  # 44.1 kHz
                sound = sound.set_channels(2)        # Stereo
                sound = sound.set_sample_width(2)    # 16-bit
                
                # Dönüştürülmüş dosyayı kaydet
                sound.export(filename, format="wav")
                print(f"Dönüştürülmüş ses dosyası kaydedildi: {filename}")
                
                # Geçici MP3 dosyasını sil
                os.remove(temp_filename)
                
                # ESP32'ye gönder
                if current_esp32_ip:
                    try:
                        from yenisi import send_wav
                        send_wav(filename, current_esp32_ip, 0.8)
                        print("Ses verisi ESP32'ye gönderildi")
                    except ImportError:
                        print("yenisi.py modülü bulunamadı")
                    except Exception as e:
                        print(f"ESP32'ye ses gönderme hatası: {e}")
                
                return filename
                
            except Exception as e:
                print(f"MP3'ten WAV'a dönüştürme hatası: {e}")
                # Hata durumunda orijinal MP3'ü çal
                pygame.mixer.music.load(temp_filename)
                pygame.mixer.music.play()
                return temp_filename
            
        except Exception as e:
            error_msg = f"gTTS text-to-speech hatası: {e}"
            print(error_msg)
    
    # Her iki yöntem de başarısız olursa son çare olarak bip sesi
    try:
        print("Text-to-speech başarısız, basit sesli bildirim kullanılıyor")
        frequency = 440  # A4 nota
        duration = 200  # milisaniye
        winsound.Beep(frequency, duration)
        time.sleep(0.1)
        winsound.Beep(frequency, duration)
        return None
    except:
        print("Hiçbir ses çalma yöntemi çalışmadı!")
        return None

def analyze_text_for_commands(text):
    """Metinde komut olup olmadığını analiz eder"""
    text = text.lower()
    commands_found = []
    
    for device, actions in COMMAND_KEYWORDS.items():
        if device in text:
            for action, command in actions.items():
                if action in text:
                    commands_found.append(command)
    
    return commands_found

def process_bot_response(text, response_text_area):
    """Metni işler ve içindeki komutları gönderir"""
    commands = analyze_text_for_commands(text.lower())
    
    if commands:
        response_text_area.config(state=tk.NORMAL)
        response_text_area.insert(tk.END, "\n[Komut Algılandı]: ")
        response_text_area.see(tk.END)
        
        executed_commands = []
        
        for command in commands:
            success = send_command_to_esp32(command)
            
            if success:
                executed_commands.append(command)
                response_text_area.insert(tk.END, f"{command} (Gönderildi) ")
            else:
                response_text_area.insert(tk.END, f"{command} (Başarısız) ")
        
        response_text_area.insert(tk.END, "\n")
        response_text_area.config(state=tk.DISABLED)
        
        return executed_commands
    
    return []

def send_command_to_esp32(command, ip_address=None):
    """ESP32'ye komut gönderir"""
    global current_esp32_ip
    
    if not ip_address and not current_esp32_ip:
        print("Uyarı: ESP32 bağlı değil!")
        return False
    
    target_ip = ip_address if ip_address else current_esp32_ip
    
    try:
        # UDP soketi oluştur
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        
        # Komutu gönder
        sock.sendto(command.encode('utf-8'), (target_ip, UDP_PORT))
        
        print(f"Komut gönderildi: {command} -> {target_ip}:{UDP_PORT}")
        return True
    
    except Exception as e:
        error_msg = f"Komut gönderme hatası: {e}"
        print(error_msg)
        return False
    
    finally:
        sock.close()

def check_auto_pump_control():
    """Otomatik pompa kontrolü"""
    global soil_moisture, last_moisture_update, auto_pump_enabled, last_auto_pump_action, auto_pump_notification_sent
    
    current_time = time.time()
    
    # Otomatik pompa kontrolü etkinse ve nem bilgisi yeniyse (son 60 saniye içinde)
    if auto_pump_enabled and last_moisture_update > 0 and current_time - last_moisture_update < 60:
        # Nem %30'un altındaysa pompayı çalıştır
        if soil_moisture < 30:
            # Son işlem üzerinden en az 30 saniye geçtiyse
            if current_time - last_auto_pump_action > 30 and not auto_pump_notification_sent:
                print(f"Otomatik pompa kontrolü: Nem %{soil_moisture} - Pompa çalıştırılıyor")
                
                # Kullanıcıya bildir
                if not auto_pump_notification_sent:
                    # Bildirim gönderildi olarak işaretle
                    auto_pump_notification_sent = True
                    
                    # Bildirim metni hazırla
                    notification_text = f"Soil moisture is very low ({soil_moisture}%). Pump activated automatically!"
                    
                    # Bildirim için özel bir mesaj oluştur
                    transcription_results.append({
                        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "text": f"[AUTOMATIC PUMP]: {notification_text}",
                        "notification": True
                    })
                    
                    # Bildirim sesi çal
                    try:
                        play_notification_sound("pump_on")
                    except Exception as e:
                        print(f"Bildirim sesi hatası: {e}")
                    
                    # Transcription kuyruğuna özel bir bildirim mesajı ekle
                    transcription_queue.put(("AUTO_PUMP_NOTIFICATION", soil_moisture))
                    
                    # Chatbot yanıtının bitmesini bekle (yaklaşık 3 saniye)
                    time.sleep(3)
                    
                    # Chatbot yanıtı bittikten sonra pompayı çalıştır
                    print("Otomatik pompa: ESP32'ye PUMP:ON komutu gönderiliyor...")
                    success = send_command_to_esp32("PUMP:ON")
                    if success:
                        print("Otomatik pompa: PUMP:ON komutu başarıyla gönderildi")
                        last_auto_pump_action = current_time
                    else:
                        print("Otomatik pompa: PUMP:ON komutu gönderilemedi!")
                        # Başarısız olursa bildirim bayrağını sıfırla
                        auto_pump_notification_sent = False

# Web sunucusu entegrasyonu
def start_web_server_thread():
    """Web sunucusunu ayrı bir thread olarak başlatır"""
    # Web veri dizinini oluştur
    if not os.path.exists(WEB_DATA_DIR):
        os.makedirs(WEB_DATA_DIR)
    
    # Web sunucusu modülünü içe aktar
    try:
        import moisture_web_app
        
        # ESP32 IP adresini ve toprak nemi bilgisini paylaş
        moisture_web_app.set_esp32_ip(current_esp32_ip)
        moisture_web_app.set_moisture(soil_moisture)
        moisture_web_app.set_pump_status(pump_status)
        
        # Web sunucusunu başlat
        web_thread = threading.Thread(
            target=moisture_web_app.start_web_server,
            kwargs={'debug': False, 'port': 5000},
            daemon=True
        )
        web_thread.start()
        
        print("Web sunucusu başlatıldı: http://localhost:5000")
        return True
    
    except ImportError:
        print("Hata: moisture_web_app.py bulunamadı.")
        return False
    
    except Exception as e:
        print(f"Web sunucusu başlatılırken hata: {e}")
        return False

def start_web_notification_checker(text_area):
    """Web bildirimlerini kontrol eden bir thread başlatır"""
    threading.Thread(
        target=check_web_notifications,
        args=(text_area,),
        daemon=True
    ).start()

def check_web_notifications(text_area):
    """Web arayüzünden gelen bildirimleri kontrol eder"""
    global pump_status
    
    while not stop_event.is_set() and web_server_running:
        try:
            # Bildirim dosyasını kontrol et
            if os.path.exists(WEB_NOTIFICATION_FILE):
                try:
                    # Dosya son değiştirilme zamanını kontrol et
                    file_mod_time = os.path.getmtime(WEB_NOTIFICATION_FILE)
                    current_time = time.time()
                    
                    # Son 5 saniye içinde değiştirilmişse dosyayı işle
                    if current_time - file_mod_time < 5:
                        # Dosyayı okumaya çalış
                        try:
                            with open(WEB_NOTIFICATION_FILE, 'r') as f:
                                notification = json.load(f)
                                
                            # Bildirimi işle
                            if (notification.get('source') == 'web' and 
                                notification.get('action') in ['on', 'off']):
                                
                                action = notification.get('action')
                                
                                # Pompa durumunu güncelle
                                pump_status = (action == 'on')
                                
                                # Web bildirimini ilet
                                print(f"Web bildirimi algılandı: Pompa {action}")
                                
                                # Chatbot yanıtı için özel mesaj oluştur
                                if action == 'on':
                                    web_message = "Pump opened via website."
                                    print("Web pompa açıldı bildirimi seslendiriliyor...")
                                    # Pompa açıldığında özel ses çal
                                    play_notification_sound("pump_on")
                                else:
                                    web_message = "Pump stopped via website."
                                    print("Web pompa kapatıldı bildirimi seslendiriliyor...")
                                    # Pompa kapandığında özel ses çal
                                    play_notification_sound("pump_off")
                                
                                # Text-to-speech ile seslendir
                                try:
                                    result = text_to_speech(web_message)
                                    print(f"Web bildirimi sesli mesaj sonucu: {result}")
                                    # Ses çalma işleminin bitmesini bekle
                                    time.sleep(1)
                                except Exception as e:
                                    print(f"Web bildirimi text-to-speech kritik hata: {e}")
                                    # Son çare olarak bildirim sesi çal
                                    play_notification_sound("command")
                                    time.sleep(1)
                                
                                # Chatbot yanıtı için kuyruğa ekle
                                transcription_queue.put(("WEB_NOTIFICATION", action))
                                print(f"Web bildirimi kuyruğa eklendi: ('WEB_NOTIFICATION', '{action}')")
                                
                                # Ses çalma işlemi bittikten sonra ESP32'ye komut gönder
                                command = "PUMP:ON" if action == 'on' else "PUMP:OFF"
                                success = send_command_to_esp32(command)
                                print(f"ESP32'ye komut gönderildi: {command} (Başarılı: {success})")
                                
                                # Bildirimi işledikten sonra dosyayı sil veya taşı
                                try:
                                    # Yedekle ve temizle
                                    backup_dir = os.path.join(WEB_DATA_DIR, "processed")
                                    if not os.path.exists(backup_dir):
                                        os.makedirs(backup_dir)
                                        
                                    # Yeni bir dosya adı oluştur
                                    backup_file = os.path.join(backup_dir, f"web_notification_{int(current_time)}.json")
                                    
                                    # Dosyayı yedekleme klasörüne taşı
                                    import shutil
                                    shutil.copy(WEB_NOTIFICATION_FILE, backup_file)
                                    
                                    # Orijinal dosyayı sil
                                    os.remove(WEB_NOTIFICATION_FILE)
                                except Exception as e:
                                    print(f"Bildirim dosyası yedeklenirken hata: {e}")
                        except json.JSONDecodeError:
                            print("Bildirim dosyası geçerli bir JSON formatında değil.")
                except Exception as e:
                    print(f"Web bildirimi işlenirken hata: {e}")
        except Exception as e:
            print(f"Web bildirimleri kontrol edilirken hata: {e}")
        
        # Kısa bir süre bekle
        time.sleep(web_notification_check_interval)

def update_moisture(value):
    """Nem değerini güncelle ve web uygulamasına bildir"""
    global soil_moisture, last_moisture_update
    
    soil_moisture = value
    last_moisture_update = time.time()
    
    # Web uygulamasını güncelle (eğer varsa)
    try:
        import moisture_web_app
        moisture_web_app.set_moisture(value)
    except:
        pass

def update_pump_status(status):
    """Pompa durumunu güncelle ve web uygulamasına bildir"""
    global pump_status
    
    pump_status = status
    
    # Web uygulamasını güncelle (eğer varsa)
    try:
        import moisture_web_app
        moisture_web_app.set_pump_status(status)
    except:
        pass

def pump_test():
    """Pompayı 3 saniye çalıştırır (test amaçlı)"""
    print("Pompa testi başlatılıyor (3 sn)...")
    send_command_to_esp32("PUMP:ON")
    time.sleep(3)
    send_command_to_esp32("PUMP:OFF")
    print("Pompa testi tamamlandı.")

if __name__ == "__main__":
    try:
        # Bildirim seslerini oluştur
        create_notification_sounds()
        
        # GUI uygulamasını başlat
        create_gui()
    except Exception as e:
        print(f"Program hatası: {e}")
        messagebox.showerror("Hata", f"Program hatası: {e}")
        
    finally:
        # Temiz şekilde sonlandır
        stop_event.set()
        # Sonuçları kaydet
        if transcription_results:
            save_transcription_results()
        print("\nProgram sonlandırıldı.") 