#!/usr/bin/env python3
"""
Basit UDP WAV Gönderici - Seri ve Küçük Paketli Sürüm
---------------------------------------------------
Daha hızlı ve küçük paketlerle ses akışı yapan optimize edilmiş sürüm.
Kullanım: python udp_audio_simpler.py wavdosyasi.wav esp32_ip_adresi [ses_seviyesi]
"""

import socket
import wave
import time
import sys
import os
import numpy as np

# Sabit Değerler
UDP_IP = "192.168.1.100"     # Varsayılan IP
UDP_PORT = 4444              # UDP Port
CHUNK_SIZE = 256             # Küçültüldü - paket boyutu (daha küçük = daha düşük gecikme)
DELAY = 0.002                # Paket arası gecikme (milisaniye) - daha küçük = daha seri
DEFAULT_VOLUME = 0.2         # Varsayılan ses seviyesi (0.1 - 1.0)

def send_wav(wav_path, ip_address=UDP_IP, volume_level=DEFAULT_VOLUME):
    """WAV dosyasını UDP üzerinden gönder - Mono optimize"""
    
    if not os.path.exists(wav_path):
        print(f"Hata: Dosya bulunamadı: {wav_path}")
        return
        
    try:
        # Yüksek performans için Buffer Size'ı arttır
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 65536)  # 64KB buffer
        
        with wave.open(wav_path, 'rb') as wav_file:
            # WAV bilgilerini al
            channels = wav_file.getnchannels()
            sample_width = wav_file.getsampwidth()
            framerate = wav_file.getframerate()
            n_frames = wav_file.getnframes()
            
            print(f"Dosya: {wav_path}")
            print(f"Kanallar: {channels}, Bit: {sample_width * 8}, Hz: {framerate}")
            print(f"Süre: {n_frames / framerate:.2f} saniye")
            print(f"Ses seviyesi: {volume_level*100:.0f}%")
            
            # ESP32'ye başlık gönder
            header = b'RIFF'
            sock.sendto(header, (ip_address, UDP_PORT))
            time.sleep(0.2)  # ESP32'nin hazırlanması için bekle
            
            # Ses verisini oku ve gönder
            print(f"Akış başlıyor: {ip_address}:{UDP_PORT}")
            
            # Optimum gecikme süresini hesapla
            bytes_per_sec = framerate * channels * sample_width
            bytes_per_ms = bytes_per_sec / 1000
            ideal_chunk = int(bytes_per_ms * 10)  # 10ms'lik veri
            
            # Paket boyutunu dinamik olarak optimize et
            if ideal_chunk < CHUNK_SIZE:
                actual_chunk_size = max(64, ideal_chunk)  # en az 64 byte
            else:
                actual_chunk_size = min(CHUNK_SIZE, 512)  # en fazla 512 byte
                
            chunks_per_sec = bytes_per_sec / actual_chunk_size
            calculated_delay = 1.0 / chunks_per_sec  # saniye başına
            
            # Gerçek gecikmeyi belirle - çok kısa olmasın
            actual_delay = max(DELAY, calculated_delay/4)
            
            print(f"Paket boyutu: {actual_chunk_size} byte")
            print(f"Veri hızı: {bytes_per_sec/1024:.1f} KB/s")
            print(f"Paket gecikmesi: {actual_delay*1000:.3f} ms")
            
            bytes_sent = 0
            start_time = time.time()
            
            # Verileri önbelleğe al - daha hızlı erişim için
            frames_to_read = n_frames
            all_data = wav_file.readframes(frames_to_read)
            
            # Stereo veriyi optimize et (sadece sağ kanalı seç)
            if channels == 2 and sample_width == 2:  # 16-bit stereo
                samples = np.frombuffer(all_data, dtype=np.int16)
                right_channel = samples[1::2]  # Sadece sağ kanalı al
                
                # Ses seviyesini ayarla (volume_level kadar azalt)
                right_channel = (right_channel * volume_level).astype(np.int16)
                
                all_data = right_channel.tobytes()
            elif sample_width == 2:  # 16-bit mono
                # Mono veri için ses seviyesini ayarla
                samples = np.frombuffer(all_data, dtype=np.int16)
                samples = (samples * volume_level).astype(np.int16)
                all_data = samples.tobytes()
            
            total_bytes = len(all_data)
            chunk_count = 0
            
            # Tüm veriyi parçalara böl ve gönder
            for i in range(0, total_bytes, actual_chunk_size):
                chunk = all_data[i:i+actual_chunk_size]
                if not chunk:
                    break
                
                sock.sendto(chunk, (ip_address, UDP_PORT))
                bytes_sent += len(chunk)
                chunk_count += 1
                
                # Her 500 pakette bir ilerleme göster
                if chunk_count % 500 == 0:
                    elapsed = time.time() - start_time
                    position = bytes_sent / len(all_data) * (n_frames / framerate)
                    rate = bytes_sent / (elapsed * 1024) if elapsed > 0 else 0
                    print(f"İlerleme: {bytes_sent/total_bytes*100:.1f}%, Poz: {position:.1f}s, Hız: {rate:.1f} KB/s")
                
                # Mikrosaniye seviyesinde zaman hassasiyeti
                time.sleep(actual_delay)
            
            # Bitirme belirteci gönder
            sock.sendto(b'DONE', (ip_address, UDP_PORT))
            
            total_time = time.time() - start_time
            print(f"Tamamlandı: {bytes_sent/1024:.1f} KB, {total_time:.1f} saniyede")
            print(f"Ortalama hız: {bytes_sent/(total_time*1024):.1f} KB/s")
            print(f"Gönderilen paket sayısı: {chunk_count}")
            
    except Exception as e:
        print(f"Hata: {e}")
    finally:
        sock.close()

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(f"Kullanım: python {sys.argv[0]} wavdosyasi.wav [esp32_ip_adresi] [ses_seviyesi]")
        print(f"  ses_seviyesi: 0.1 (çok kısık) - 1.0 (tam ses), varsayılan: {DEFAULT_VOLUME}")
        sys.exit(1)
    
    wav_path = sys.argv[1]
    
    ip_address = UDP_IP
    if len(sys.argv) >= 3:
        ip_address = sys.argv[2]
    
    volume = DEFAULT_VOLUME
    if len(sys.argv) >= 4:
        try:
            volume = float(sys.argv[3])
            if volume < 0.1:
                volume = 0.1
            elif volume > 1.0:
                volume = 1.0
        except:
            print(f"Hata: Ses seviyesi 0.1-1.0 arasında bir sayı olmalıdır. Varsayılan: {DEFAULT_VOLUME} kullanılıyor.")
    
    send_wav(wav_path, ip_address, volume) 