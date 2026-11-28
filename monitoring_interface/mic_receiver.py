import socket
import threading
import queue
import time
import numpy as np
import sounddevice as sd
import os
from datetime import datetime
import wave

# ===== SES AYARLARI =====
SAMPLE_RATE = 16000      # ESP32'deki örnekleme hızıyla aynı olmalı
CHANNELS = 1             # Mono ses
DTYPE = np.int16         # 16-bit ses
BUFFER_SIZE = 1024       # Her ses çıkışı bloğunda kaç örnek
AUDIO_QUEUE_SIZE = 100   # Ses tamponu kuyruk boyutu

# ===== UDP AYARLARI =====
UDP_PORT = 4444      # ESP32 ile aynı port olmalı

# ===== GLOBAL DEĞİŞKENLER =====
audio_queue = queue.Queue(maxsize=AUDIO_QUEUE_SIZE)
stop_event = threading.Event()
connected = False
current_esp32_ip = None
last_packet_number = None
packet_loss = 0
total_packets = 0

def get_local_ip():
    """Bilgisayarın yerel IP adresini alır"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # Gerçekten bağlanmaz ama IP adresini almak için kullanılır
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        return ip
    except Exception as e:
        print(f"IP adresi alınamadı: {e}")
        return "127.0.0.1"
    finally:
        s.close()

def udp_receiver():
    """UDP üzerinden ses verilerini alır"""
    global connected, current_esp32_ip, last_packet_number, packet_loss, total_packets
    
    # UDP soketi oluştur ve belirtilen portu dinle
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    
    try:
        # Tüm ağ arayüzlerinden gelen UDP paketlerini dinle
        sock.bind(("0.0.0.0", UDP_PORT))
        sock.settimeout(1.0)  # Zaman aşımı 1 saniye
        
        print(f"UDP dinleniyor: 0.0.0.0:{UDP_PORT}")
        
        while not stop_event.is_set():
            try:
                # UDP paketi al
                data, addr = sock.recvfrom(4096)
                
                if not connected or current_esp32_ip != addr[0]:
                    current_esp32_ip = addr[0]
                    connected = True
                    print(f"ESP32 bağlandı: {addr[0]}")
                
                # Kontrol mesajlarını işle
                if len(data) < 20:  # Kısa mesajlar muhtemelen kontrol mesajları
                    try:
                        message = data.decode('utf-8', errors='ignore')
                        print(f"ESP32'den mesaj ({addr[0]}): {message}")
                        
                        # Konfigürasyon mesajını işle
                        if "CONFIG:" in message:
                            parts = message.split(':')[1].split(',')
                            print("Ses konfigürasyonu:")
                            for part in parts:
                                print(f"  {part}")
                        continue
                    except:
                        pass  # Decode edilemezse ses verisi olarak işle
                
                # Ses verisi işleme
                if len(data) > 4:  # En az 4 byte (paket başlığı) olmalı
                    # Paket numarasını al (ilk 4 byte) - BIG ENDIAN formatında (eski kodla aynı)
                    packet_number = (data[0] << 24) | (data[1] << 16) | (data[2] << 8) | data[3]
                    
                    # Paket kaybı kontrolü
                    if last_packet_number is not None and packet_number != last_packet_number + 1:
                        loss = packet_number - last_packet_number - 1
                        packet_loss += loss
                        if loss > 0 and loss < 100:  # Sadece makul paket kayıplarını göster
                            print(f"Paket kaybı: {loss} paket")
                    
                    last_packet_number = packet_number
                    total_packets += 1
                    
                    # Ses verisini (4. byte'dan sonrası) kuyruğa ekle
                    audio_data = data[4:]
                    
                    # Ses verilerini her 1000 pakette bir kontrol et
                    if total_packets % 1000 == 0 and len(audio_data) > 0:
                        samples = np.frombuffer(audio_data, dtype=np.int16)
                        min_val = np.min(samples) if len(samples) > 0 else 0
                        max_val = np.max(samples) if len(samples) > 0 else 0
                        mean_val = np.mean(samples) if len(samples) > 0 else 0
                        print(f"Ses verisi: Min={min_val}, Max={max_val}, Ortalama={mean_val:.2f}")
                    
                    try:
                        audio_queue.put(audio_data, block=False)
                    except queue.Full:
                        # Kuyruk doluysa, eski veriyi at
                        try:
                            audio_queue.get_nowait()
                            audio_queue.put(audio_data, block=False)
                        except:
                            pass
            
            except socket.timeout:
                # Zaman aşımı - normal, devam et
                continue
            except Exception as e:
                print(f"UDP alıcı hatası: {e}")
                time.sleep(0.1)  # Hata durumunda kısa bir bekleme
    
    except Exception as e:
        print(f"UDP soketi oluşturma hatası: {e}")
    finally:
        print("UDP alıcı durduruldu")
        sock.close()

def audio_callback(outdata, frames, time, status):
    """Ses çıkışı için geri çağırma fonksiyonu"""
    if status:
        print(f"Ses cihazı durum: {status}")
    
    # Kuyruktaki verileri topla
    buffer = bytearray()
    
    try:
        # Gereken veri miktarını hesapla
        required_bytes = frames * CHANNELS * 2  # 16-bit = 2 byte
        
        # Kuyruktan veri oku
        while len(buffer) < required_bytes:
            try:
                chunk = audio_queue.get(block=True, timeout=0.01)
                buffer.extend(chunk)
            except queue.Empty:
                # Zaman aşımı - eldeki veriyle devam et
                break
        
        # Tampon çok doluysa uyarı
        if audio_queue.qsize() > AUDIO_QUEUE_SIZE * 0.9:
            print(f"Uyarı: Ses tamponu kritik seviyede dolu (%{int(audio_queue.qsize() / AUDIO_QUEUE_SIZE * 100)})")
            # Tamponun yarısını boşalt
            for _ in range(int(AUDIO_QUEUE_SIZE * 0.5)):
                try:
                    audio_queue.get_nowait()
                except queue.Empty:
                    break
        
        # Veriyi ses verisine dönüştür
        if len(buffer) > 0:
            # Yeterli veri var mı?
            if len(buffer) >= required_bytes:
                samples = np.frombuffer(buffer[:required_bytes], dtype=DTYPE)
                
                # Ses seviyesini artır (eski kodla uyumlu olması için)
                samples = samples * 2.0
                
                outdata[:] = samples.reshape(-1, CHANNELS)
            else:
                # Yetersiz veri - kısmen doldur, kalanı sessizlikle tamamla
                samples = np.frombuffer(buffer, dtype=DTYPE)
                samples_count = len(samples)
                if samples_count > 0:
                    # Ses seviyesini artır
                    samples = samples * 2.0
                    
                    frames_to_fill = min(frames, samples_count)
                    outdata[:frames_to_fill] = samples[:frames_to_fill].reshape(-1, CHANNELS)
                    outdata[frames_to_fill:] = 0
                else:
                    outdata[:] = 0
        else:
            # Hiç veri yoksa sessizlik
            outdata[:] = 0
    
    except Exception as e:
        print(f"Ses geri çağırma hatası: {e}")
        outdata[:] = 0

def save_audio_to_file(filename, duration=None):
    """UDP'den gelen ses verilerini WAV dosyasına kaydeder"""
    output_dir = "recordings"
    if not os.path.exists(output_dir):
        os.makedirs(output_dir)
    
    full_path = os.path.join(output_dir, filename)
    
    # WAV dosyası hazırla
    wav_file = wave.open(full_path, 'wb')
    wav_file.setnchannels(CHANNELS)
    wav_file.setsampwidth(2)  # 16-bit = 2 byte
    wav_file.setframerate(SAMPLE_RATE)
    
    start_time = time.time()
    total_bytes = 0
    
    try:
        print(f"Kayıt başladı: {full_path}")
        print("Durdurmak için Ctrl+C tuşlarına basın...")
        
        # İkinci bir ses kuyruğu oluştur (hem çalma hem kayıt için)
        record_queue = queue.Queue()
        
        last_status_time = time.time()
        
        while not stop_event.is_set():
            try:
                # Ana ses kuyruğundan veri al
                audio_data = audio_queue.get(block=True, timeout=0.5)
                
                # Hem oynatma kuyruğuna hem de kayıt kuyruğuna ekle
                record_queue.put(audio_data)
                audio_queue.put(audio_data)
                
                # Kayıt kuyruğundaki veriyi dosyaya yaz
                while not record_queue.empty():
                    data = record_queue.get()
                    wav_file.writeframes(data)
                    total_bytes += len(data)
                
                # Süre kontrolü
                elapsed = time.time() - start_time
                if duration and elapsed >= duration:
                    print(f"Kayıt süresi doldu ({duration} saniye)")
                    break
                
                # Sadece 5 saniyede bir durum mesajı göster
                current_time = time.time()
                if current_time - last_status_time >= 5:
                    minutes = int(elapsed) // 60
                    seconds = int(elapsed) % 60
                    print(f"Kayıt: {minutes:02d}:{seconds:02d} | "
                          f"Boyut: {total_bytes/1024/1024:.2f} MB")
                    last_status_time = current_time
                    
            except queue.Empty:
                if not connected:
                    print("\nSes akışı kesildi, kayıt bekleniyor...")
    
    except KeyboardInterrupt:
        print("\nKayıt kullanıcı tarafından durduruldu.")
    finally:
        wav_file.close()
        elapsed = time.time() - start_time
        minutes = int(elapsed) // 60
        seconds = int(elapsed) % 60
        
        print(f"\nKayıt tamamlandı: {full_path}")
        print(f"Toplam süre: {minutes:02d}:{seconds:02d}")
        print(f"Dosya boyutu: {os.path.getsize(full_path)/1024/1024:.2f} MB")

def list_audio_devices():
    """Kullanılabilir ses cihazlarını listeler"""
    print("\nKullanılabilir ses çıkış cihazları:")
    print("--------------------------------")
    
    try:
        devices = sd.query_devices()
        output_devices = []
        
        for i, dev in enumerate(devices):
            if dev['max_output_channels'] > 0:
                print(f"{i}: {dev['name']} (Çıkış kanalları: {dev['max_output_channels']})")
                output_devices.append(i)
        
        return output_devices
    except Exception as e:
        print(f"Ses cihazları listelenirken hata: {e}")
        return []

def select_audio_device(output_devices):
    """Kullanıcıya ses çıkış cihazı seçtirir"""
    if not output_devices:
        print("Hiçbir ses çıkış cihazı bulunamadı!")
        return None
        
    if len(output_devices) == 1:
        device_id = output_devices[0]
        try:
            device_info = sd.query_devices(device_id)
            print(f"\nOtomatik olarak seçilen ses çıkış cihazı: {device_info['name']}")
            return device_id
        except Exception as e:
            print(f"Ses cihazı bilgisi alınamadı: {e}")
            return None
    
    while True:
        try:
            selection = input("\nKullanmak istediğiniz ses çıkış cihazının numarasını girin: ")
            device_id = int(selection)
            if device_id in output_devices:
                return device_id
            print("Hatalı numara! Lütfen listeden bir numara seçin.")
        except ValueError:
            print("Lütfen geçerli bir sayı girin.")
        except Exception as e:
            print(f"Hata: {e}")

def show_network_info():
    """Ağ bilgilerini gösterir"""
    local_ip = get_local_ip()
    print("\n🌐 Ağ Bilgileri 🌐")
    print("----------------")
    print(f"Bu bilgisayarın IP adresi: {local_ip}")
    print(f"UDP dinleme portu: {UDP_PORT}")
    print("\nESP32 kodundaki ayarlar şöyle olmalı:")
    print(f"const char* PC_IP_ADDRESS = \"{local_ip}\";  // PC'nin IP adresi")
    print(f"const int MIC_UDP_PORT = {UDP_PORT};         // Mikrofon UDP portu")
    print("\nBu bilgileri ESP32 koduna ekleyin ve yükleyin.")

def clear_screen():
    """Ekranı temizler"""
    os.system('cls' if os.name == 'nt' else 'clear')

def show_header():
    """Program başlığını gösterir"""
    clear_screen()
    print("🎤 ESP32-S3 Wi-Fi Mikrofon Alıcısı 🎤")
    print("================================")
    print("Bu program ESP32-S3 mikrofondan gelen sesi")
    print("Wi-Fi üzerinden alıp bilgisayarınızdan çalar.")

def main():
    show_header()
    show_network_info()
    
    # Ses cihazlarını listele ve seç
    output_devices = list_audio_devices()
    selected_device = select_audio_device(output_devices)
    
    if selected_device is None:
        print("\n❌ Ses çıkış cihazı bulunamadı veya seçilemedi.")
        return
    
    # UDP alıcı thread'i başlat
    udp_thread = threading.Thread(target=udp_receiver, daemon=True)
    udp_thread.start()
    
    # Ses dosyasına kaydetme seçeneği
    save_to_file = input("\nSes akışını WAV dosyasına kaydetmek istiyor musunuz? (E/H): ").strip().lower() == 'e'
    record_thread = None
    
    if save_to_file:
        timestamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        filename = f"esp32_wifi_mikrofon_{timestamp}.wav"
        
        # Kayıt süresi
        duration = None
        duration_input = input("Kayıt süresi (saniye, sınırsız için boş bırakın): ").strip()
        if duration_input:
            try:
                duration = int(duration_input)
            except ValueError:
                print("Geçersiz süre, sınırsız kayıt yapılacak.")
        
        # Kayıt thread'i başlat
        record_thread = threading.Thread(target=save_audio_to_file, args=(filename, duration), daemon=True)
        record_thread.start()
    
    try:
        # Ses çıkışını başlat
        device_info = sd.query_devices(selected_device)
        print(f"\n✓ Ses çıkışı '{device_info['name']}' üzerinden başlatılıyor...")
        
        with sd.OutputStream(
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            device=selected_device,
            dtype=DTYPE,
            callback=audio_callback,
            blocksize=BUFFER_SIZE
        ):
            print("\n✓ Ses çıkışı hazır!")
            print("  ESP32'den ses verisi bekleniyor...")
            print("  Durdurmak için Ctrl+C tuşlarına basın...\n")
            
            # Ana döngü - durum göstergesini güncelle
            last_display_time = time.time()
            start_time = time.time()
            
            while not stop_event.is_set():
                current_time = time.time()
                elapsed = current_time - start_time
                
                # Sadece her 3 saniyede bir durum mesajını güncelle
                if current_time - last_display_time >= 3:
                    # Tampon durumu
                    queue_size = audio_queue.qsize()
                    buffer_percent = min(100, int(queue_size / AUDIO_QUEUE_SIZE * 100))
                    
                    # Paket kaybı
                    loss_percent = 0
                    if total_packets > 0:
                        loss_percent = min(100, (packet_loss / (total_packets + packet_loss)) * 100)
                    
                    # Durum mesajı
                    minutes = int(elapsed) // 60
                    seconds = int(elapsed) % 60
                    
                    status = "Bağlı ✓" if connected else "Bekleniyor..."
                    esp_ip = current_esp32_ip if current_esp32_ip else "---"
                    
                    print(f"\rDurum: {status} | "
                          f"ESP32: {esp_ip} | "
                          f"Süre: {minutes:02d}:{seconds:02d} | "
                          f"Tampon: %{buffer_percent} | "
                          f"Paket kaybı: %{loss_percent:.1f}", end="")
                    
                    last_display_time = current_time
                
                time.sleep(0.1)
    
    except KeyboardInterrupt:
        print("\n\nProgram kullanıcı tarafından durduruldu.")
    except Exception as e:
        print(f"\nHata: {e}")
    finally:
        # Temiz şekilde sonlandır
        stop_event.set()
        if udp_thread.is_alive():
            udp_thread.join(timeout=1.0)
        print("\nProgram sonlandırıldı.")

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n\nProgram kullanıcı tarafından sonlandırıldı.")
    except Exception as e:
        print(f"\nBeklenmeyen hata: {e}")
        print("Gerekli kütüphaneleri yüklemek için:")
        print("pip install numpy sounddevice") 