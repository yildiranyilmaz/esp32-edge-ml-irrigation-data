#include <WiFi.h>
#include <WiFiUdp.h>
#include <driver/i2s.h>
#include <string.h>

// WiFi settings
const char *ssid = "YOUR_WIFI_SSID";
const char *password = "YOUR_WIFI_PASSWORD";

// UDP settings
const int UDP_PORT = 4444; // Tek port kullanılacak

// PC IP settings - microphone data target
const char *PC_IP_ADDRESS = "192.168.137.1"; // BURAYA BİLGİSAYARINIZIN IP ADRESİNİ YAZIN!

const int CHUNK_SIZE = 512; // Eski kodla aynı boyut kullanıldı

// I2S speaker output pin configuration
const int I2S_BCLK = 10; // Bit Clock (BCLK) -> PCM5102 BCK
const int I2S_LRCK = 9;  // Word Clock (LRCK) -> PCM5102 LRCK
const int I2S_DOUT = 8;  // Data Out (SD) -> PCM5102 DIN

// I2S microphone input pin configuration - INMP441 veya benzer I2S mikrofon
#define I2S_WS_PIN 4  // Word Select (WS) pini, "LRC" pini
#define I2S_SD_PIN 5  // Serial Data (SD) pini, "DOUT" pini
#define I2S_SCK_PIN 6 // Serial Clock (SCK) pini, "BCLK" pini

// I2S configuration
i2s_port_t I2S_PORT = I2S_NUM_0;     // For speaker output
i2s_port_t I2S_MIC_PORT = I2S_NUM_1; // For microphone input
int SAMPLE_RATE = 44100;             // Default, will be updated by CONFIG message
int BITS_PER_SAMPLE = 16;            // Default, will be updated by CONFIG message
int AUDIO_CHANNELS = 2;              // Default, will be updated by CONFIG message
int MIC_SAMPLE_RATE = 16000;         // Microphone sample rate

// Buffer for UDP packets
uint8_t packetBuffer[CHUNK_SIZE + 4]; // +4 for packet number header
uint8_t micBuffer[CHUNK_SIZE];        // Buffer for microphone data
uint32_t lastPacketNumber = 0;
uint32_t micPacketNumber = 0;
bool receivedConfig = false;

// Speaker UDP streaming settings
#define SPEAKER_UDP_BUFFER_SIZE 1436
uint8_t speakerUdpBuffer[SPEAKER_UDP_BUFFER_SIZE];
uint32_t totalSpeakerBytesReceived = 0;
bool speakerUdpStreamActive = false;
TaskHandle_t speakerUdpStreamTask = NULL;

// Eskisiyle uyumlu ses paketleri için buffer
uint8_t audioPacket[CHUNK_SIZE + 4]; // +4 for packet header
int32_t raw_samples[CHUNK_SIZE / 4]; // 32-bit samples

// Create WiFiUDP instances
WiFiUDP udp;    // For receiving audio
WiFiUDP micUdp; // For sending microphone data

// Task handle for microphone handling
TaskHandle_t micTaskHandle = NULL;

// Host IP address for sending mic data back
IPAddress hostIP;

// Global değişkenler ekle
SemaphoreHandle_t i2sMutex = NULL;
bool isProcessingAudio = false;

// Röle ve nem sensörü pinleri
#define RELAY_PIN 3       // Ters lojik röle
#define SOIL_SENSOR_PIN 7 // Nem sensörü (analog giriş)

unsigned long lastSoilSend = 0;

#define SOIL_MOISTURE_PIN 7           // Nem sensörü (analog giriş)
#define THRESHOLD 2000                // Nem eşik değeri
#define wateringDuration 8000         // Sulama süresi (ms)
#define autoWateringInterval 21600000 // 6 saat (ms)

// Sulama kontrol değişkenleri
bool manualWatering = false;
unsigned long manualWateringEndTime = 0;
unsigned long lastAutoWateringTime = 0;

void setup()
{
  Serial.begin(115200);
  delay(1000); // Give time for serial monitor to connect

  Serial.println("\n\n=== ESP32 Audio UDP Başlatılıyor ===");
  Serial.println("Debug: Setup başladı");

  // Connect to WiFi
  Serial.printf("WiFi ağına bağlanıyor: %s ", ssid);
  WiFi.begin(ssid, password);

  int wifi_attempt = 0;
  while (WiFi.status() != WL_CONNECTED && wifi_attempt < 20)
  {
    delay(500);
    Serial.print(".");
    wifi_attempt++;
  }

  if (WiFi.status() == WL_CONNECTED)
  {
    Serial.println("\nWiFi bağlantısı başarılı!");
    Serial.print("IP adresi: ");
    Serial.println(WiFi.localIP());
  }
  else
  {
    Serial.println("\nWiFi bağlantısı başarısız!");
    Serial.println("Lütfen WiFi ayarlarını kontrol edin.");
    return;
  }

  // Start UDP for receiving audio and sending microphone data
  Serial.printf("UDP dinleyici başlatılıyor (port %d)...\n", UDP_PORT);
  if (udp.begin(UDP_PORT))
  {
    Serial.println("UDP dinleyici başarıyla başlatıldı");
  }
  else
  {
    Serial.println("UDP dinleyici başlatılamadı!");
    return;
  }

  // Convert PC IP address string to IPAddress
  bool validPcIp = hostIP.fromString(PC_IP_ADDRESS);
  if (validPcIp)
  {
    Serial.printf("Mikrofon verisi PC'ye gönderilecek: %s:%d\n", PC_IP_ADDRESS, UDP_PORT);
  }
  else
  {
    Serial.println("UYARI: Geçersiz PC IP adresi! PC_IP_ADDRESS değerini güncelleyin.");
    Serial.println("Mevcut PC IP adresi: " + String(PC_IP_ADDRESS));
    return;
  }

  // Initialize I2S for speaker
  setupI2S();

  // Setup microphone I2S
  Serial.println("Mikrofon I2S ayarlanıyor...");
  if (setupMicI2S())
  {
    Serial.println("Mikrofon I2S başarıyla ayarlandı");

    // Start microphone task
    Serial.println("Mikrofon görevi başlatılıyor...");
    xTaskCreate(microphoneTask, "microphone_task", 8192, NULL, 1, &micTaskHandle);

    if (micTaskHandle == NULL)
    {
      Serial.println("HATA: Mikrofon görevi oluşturulamadı!");
    }
    else
    {
      Serial.println("Mikrofon görevi başlatıldı");
    }
  }
  else
  {
    Serial.println("HATA: Mikrofon I2S ayarlanamadı!");
  }

  // Start speaker UDP streaming
  startSpeakerUdpStreaming();

  // Mutex oluştur
  i2sMutex = xSemaphoreCreateMutex();
  if (i2sMutex == NULL)
  {
    Serial.println("Mutex oluşturulamadı!");
    return;
  }

  // Röle pinini çıkış olarak ayarla ve kapalı konuma getir (ters lojik)
  pinMode(RELAY_PIN, OUTPUT);
  digitalWrite(RELAY_PIN, HIGH); // Ters lojik: HIGH = kapalı

  Serial.println("Kurulum tamamlandı");
}

void setupI2S()
{
  Serial.printf("Hoparlör I2S ayarlanıyor... Örnekleme hızı: %d Hz, Bit: %d, Kanal: %d\n",
                SAMPLE_RATE, BITS_PER_SAMPLE, AUDIO_CHANNELS);

  const i2s_config_t i2s_config = {
      .mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_TX),
      .sample_rate = SAMPLE_RATE,
      .bits_per_sample = I2S_BITS_PER_SAMPLE_16BIT,
      .channel_format = I2S_CHANNEL_FMT_ONLY_RIGHT, // Stereo format
      .communication_format = I2S_COMM_FORMAT_STAND_I2S,
      .intr_alloc_flags = ESP_INTR_FLAG_LEVEL1,
      .dma_buf_count = 16,
      .dma_buf_len = 256,
      .use_apll = true,
      .tx_desc_auto_clear = true,
      .fixed_mclk = 0};

  const i2s_pin_config_t pin_config = {
      .bck_io_num = I2S_BCLK,
      .ws_io_num = I2S_LRCK,
      .data_out_num = I2S_DOUT,
      .data_in_num = I2S_PIN_NO_CHANGE};

  // Initialize I2S with config
  i2s_driver_install(I2S_PORT, &i2s_config, 0, NULL);
  i2s_set_pin(I2S_PORT, &pin_config);
  i2s_start(I2S_PORT);
}

bool setupMicI2S()
{
  Serial.printf("Mikrofon I2S ayarlanıyor... Örnekleme hızı: %d Hz\n", MIC_SAMPLE_RATE);

  // Eski çalışan kodla aynı I2S yapılandırması
  const i2s_config_t i2s_mic_config = {
      .mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_RX),
      .sample_rate = MIC_SAMPLE_RATE,
      .bits_per_sample = I2S_BITS_PER_SAMPLE_32BIT, // 32-bit örnekleme (eski çalışan kodla aynı)
      .channel_format = I2S_CHANNEL_FMT_ONLY_LEFT,  // Tek kanal kullanımı (eski çalışan kodla aynı)
      .communication_format = I2S_COMM_FORMAT_STAND_I2S,
      .intr_alloc_flags = ESP_INTR_FLAG_LEVEL1,
      .dma_buf_count = 8,
      .dma_buf_len = 64,
      .use_apll = false,
      .tx_desc_auto_clear = false,
      .fixed_mclk = 0};

  const i2s_pin_config_t mic_pin_config = {
      .bck_io_num = I2S_SCK_PIN,
      .ws_io_num = I2S_WS_PIN,
      .data_out_num = I2S_PIN_NO_CHANGE,
      .data_in_num = I2S_SD_PIN};

  // Initialize I2S for microphone
  esp_err_t err = i2s_driver_install(I2S_MIC_PORT, &i2s_mic_config, 0, NULL);
  if (err != ESP_OK)
  {
    Serial.printf("I2S sürücü kurulumu hatası: %d\n", err);
    return false;
  }

  err = i2s_set_pin(I2S_MIC_PORT, &mic_pin_config);
  if (err != ESP_OK)
  {
    Serial.printf("I2S pin ayarı hatası: %d\n", err);
    return false;
  }

  err = i2s_start(I2S_MIC_PORT);
  if (err != ESP_OK)
  {
    Serial.printf("I2S başlatma hatası: %d\n", err);
    return false;
  }

  Serial.println("Mikrofon I2S başarıyla yapılandırıldı ve başlatıldı");
  return true;
}

// Microphone task to read from I2S and send via UDP
void microphoneTask(void *parameter)
{
  size_t bytes_read = 0;

  Serial.println("Mikrofon görevi başladı");
  Serial.printf("Mikrofon verisi PC'ye gönderiliyor: %s:%d\n", PC_IP_ADDRESS, UDP_PORT);

  while (true)
  {
    // Eski çalışan kodla aynı yöntem: 32-bit veri oku
    esp_err_t result = i2s_read(I2S_MIC_PORT, raw_samples, sizeof(raw_samples), &bytes_read, 100);

    if (result != ESP_OK)
    {
      Serial.printf("I2S okuma hatası: %d\n", result);
      vTaskDelay(pdMS_TO_TICKS(100)); // Hata durumunda bekleme
      continue;
    }

    if (bytes_read > 0)
    {
      int samples_read = bytes_read / 4; // 32-bit = 4 byte

      // Paket numarasını ekle (BIG ENDIAN - eski sistemle uyumlu)
      audioPacket[0] = (micPacketNumber >> 24) & 0xFF;
      audioPacket[1] = (micPacketNumber >> 16) & 0xFF;
      audioPacket[2] = (micPacketNumber >> 8) & 0xFF;
      audioPacket[3] = micPacketNumber & 0xFF;

      // SPH0645'den gelen 32-bit verileri 16-bit'e dönüştür ve pakete ekle
      for (int i = 0; i < samples_read; i++)
      {
        // 32-bit to 16-bit conversion
        int16_t sample = raw_samples[i] >> 16;

        // 16-bit veriyi Little Endian formatında pakete ekle
        audioPacket[4 + i * 2] = sample & 0xFF;            // Düşük byte
        audioPacket[4 + i * 2 + 1] = (sample >> 8) & 0xFF; // Yüksek byte
      }

      // Paket boyutu = 4 byte başlık + 2 byte/örnek * samples_read
      int packetSize = 4 + (samples_read * 2);

      // Debug: Her 5000 pakette bir ses verisi değerlerini göster
      if (micPacketNumber % 5000 == 0)
      {
        Serial.print("Ses verisi örneği: ");
        for (int i = 0; i < 5 && i < samples_read; i++)
        {
          Serial.printf("%d ", (int16_t)(raw_samples[i] >> 16));
        }
        Serial.println();
      }

      // Send packet to PC
      micUdp.beginPacket(hostIP, UDP_PORT); // UDP_PORT kullan
      micUdp.write(audioPacket, packetSize);
      micUdp.endPacket();

      // Log periodically
      if (micPacketNumber % 1000 == 0)
      {
        Serial.printf("Mikrofon paketi gönderildi #%u, %d bytes -> %s:%d\n",
                      micPacketNumber, packetSize, PC_IP_ADDRESS, UDP_PORT);
      }

      micPacketNumber++;
    }
    else
    {
      Serial.println("Mikrofon verisi okunamadı (0 byte)");
    }

    // Small delay to prevent task from consuming too much CPU
    vTaskDelay(1);
  }
}

// Parse CONFIG message in format "CONFIG:44100,2,16"
bool parseConfig(char *configMsg)
{
  if (strncmp(configMsg, "CONFIG:", 7) != 0)
  {
    return false;
  }

  char *token = strtok(configMsg + 7, ",");
  if (token != NULL)
  {
    SAMPLE_RATE = atoi(token);

    token = strtok(NULL, ",");
    if (token != NULL)
    {
      AUDIO_CHANNELS = atoi(token);

      token = strtok(NULL, ",");
      if (token != NULL)
      {
        BITS_PER_SAMPLE = atoi(token);
        return true;
      }
    }
  }
  return false;
}

void speakerUdpStreamTask_func(void *pvParameters)
{
  uint8_t speakerUdpBuffer[SPEAKER_UDP_BUFFER_SIZE];
  bool isStreaming = false;
  bool isConfigReceived = false;
  int sampleRate = 44100;
  int bitsPerSample = 16;
  int channels = 2;

  while (1)
  {
    int packetSize = udp.parsePacket();

    if (packetSize)
    {
      int len = udp.read(speakerUdpBuffer, SPEAKER_UDP_BUFFER_SIZE);

      // Komut kontrolü: Kısa UDP paketleri komut olabilir
      if (len < 20)
      {
        String message = String((char *)speakerUdpBuffer, len);
        if (message.startsWith("PUMP:"))
        {
          processCommand(message);
        }
      }

      // RIFF başlığını kontrol et
      if (len >= 4 && memcmp(speakerUdpBuffer, "RIFF", 4) == 0)
      {
        Serial.println("Yeni ses akışı başlıyor");
        i2s_zero_dma_buffer(I2S_NUM_0);
        isStreaming = true;
        isConfigReceived = false;
        isProcessingAudio = true;
        i2s_set_sample_rates(I2S_NUM_0, sampleRate);
        continue;
      }
      if (len >= 4 && memcmp(speakerUdpBuffer, "DONE", 4) == 0)
      {
        Serial.println("Ses akışı tamamlandı");
        i2s_zero_dma_buffer(I2S_NUM_0);
        const uint8_t readyMsg[] = "READY";
        udp.beginPacket(udp.remoteIP(), udp.remotePort());
        udp.write(readyMsg, sizeof(readyMsg) - 1);
        udp.endPacket();
        isStreaming = false;
        isConfigReceived = false;
        isProcessingAudio = false;
        continue;
      }
      if (len >= 6 && memcmp(speakerUdpBuffer, "CONFIG", 6) == 0)
      {
        char configStr[32];
        memcpy(configStr, speakerUdpBuffer + 7, len - 7);
        configStr[len - 7] = 0;
        char *token = strtok(configStr, ",");
        if (token)
          sampleRate = atoi(token);
        token = strtok(NULL, ",");
        if (token)
          channels = atoi(token);
        token = strtok(NULL, ",");
        if (token)
          bitsPerSample = atoi(token);
        Serial.printf("Ses konfigürasyonu: %d Hz, %d bit, %d kanal\n", sampleRate, bitsPerSample, channels);
        i2s_set_sample_rates(I2S_NUM_0, sampleRate);
        isConfigReceived = true;
        continue;
      }
      // Ses verisi
      if (isStreaming && len > 0)
      {
        size_t bytesWritten = 0;
        esp_err_t err = i2s_write(I2S_NUM_0, speakerUdpBuffer, len, &bytesWritten, portMAX_DELAY);
        if (err != ESP_OK)
        {
          Serial.printf("I2S yazma hatası: %d\n", err);
          i2s_driver_uninstall(I2S_NUM_0);
          setupI2S();
        }
      }
    }
    vTaskDelay(pdMS_TO_TICKS(1));
  }
}

void startSpeakerUdpStreaming()
{
  if (!speakerUdpStreamActive)
  {
    speakerUdpStreamActive = true;

    xTaskCreatePinnedToCore(
        speakerUdpStreamTask_func,
        "SpeakerUdpStream",
        4096,
        NULL,
        1,
        &speakerUdpStreamTask,
        0);
  }
}

void stopSpeakerUdpStreaming()
{
  speakerUdpStreamActive = false;
  vTaskDelay(50 / portTICK_PERIOD_MS);
  speakerUdpStreamTask = NULL;

  int16_t *silence = (int16_t *)calloc(1024, sizeof(int16_t));
  if (silence)
  {
    size_t bytesWritten;
    i2s_write(I2S_PORT, silence, 1024 * sizeof(int16_t), &bytesWritten, portMAX_DELAY);
    free(silence);
  }
}

void loop()
{
  static unsigned long lastCheck = 0;
  unsigned long currentMillis = millis();

  // Her 5 saniyede bir durum kontrolü
  if (millis() - lastCheck > 5000)
  {
    lastCheck = millis();

    if (speakerUdpStreamActive && speakerUdpStreamTask == NULL)
    {
      Serial.println("Speaker UDP streaming task terminated unexpectedly. Restarting...");
      speakerUdpStreamActive = false;
      delay(500);
      startSpeakerUdpStreaming();
    }

    Serial.printf("Speaker UDP Status - Active: %d, Port: %d, Processing: %d\n",
                  speakerUdpStreamActive, UDP_PORT, isProcessingAudio);
  }

  // Nem sensörü okuma ve sulama kontrolü
  int soilMoisture = analogRead(SOIL_MOISTURE_PIN);
  Serial.print("Toprak Nemi: ");
  Serial.println(soilMoisture);

  // Manuel sulama kontrolü
  if (manualWatering)
  {
    if (currentMillis >= manualWateringEndTime)
    {
      Serial.println("Manuel sulama tamamlandı.");
      digitalWrite(RELAY_PIN, HIGH);
      manualWatering = false;
    }
  }
  // Otomatik sulama: 6 saatte bir ve nem düşükse
  else if (soilMoisture > THRESHOLD && (currentMillis - lastAutoWateringTime >= autoWateringInterval))
  {
    Serial.println("Nem düşük, otomatik pompa çalıştırılıyor...");
    digitalWrite(RELAY_PIN, LOW);
    delay(wateringDuration); // kısa süreli çalıştırma
    digitalWrite(RELAY_PIN, HIGH);
    lastAutoWateringTime = currentMillis;
    Serial.println("Otomatik sulama tamamlandı.");
  }

  // 10 saniyede bir nem oranı gönder
  if (millis() - lastSoilSend > 10000)
  {
    lastSoilSend = millis();
    int rawValue = analogRead(SOIL_SENSOR_PIN);
    // Değeri 0-100 aralığına dönüştür (4095=kuru, 1750=sulu)
    int soilPercent = map(rawValue, 4095, 1750, 0, 100);
    if (soilPercent < 0)
      soilPercent = 0;
    if (soilPercent > 100)
      soilPercent = 100;
    String soilMsg = "SOIL:" + String(soilPercent);
    udp.beginPacket(hostIP, UDP_PORT);
    udp.write((const uint8_t *)soilMsg.c_str(), soilMsg.length());
    udp.endPacket();
    Serial.println("[Gerçek] Nem değeri gönderildi: " + soilMsg + " (raw=" + String(rawValue) + ")");
  }

  delay(10000); // sensör okumasını çok sık yapmamak için küçük bekleme
}

// Komutları işle (ör: PUMP:ON, PUMP:OFF)
void processCommand(const String &cmd)
{
  if (cmd == "PUMP:ON")
  {
    digitalWrite(RELAY_PIN, LOW); // Aç (ters lojik)
    Serial.println("Pompa açıldı");

    // 3 saniye sonra pompayı kapat
    static unsigned long pumpStartTime = 0;
    pumpStartTime = millis();

    // Pompa durumunu bildir
    String response = "Pump activated.";
    udp.beginPacket(hostIP, UDP_PORT);
    udp.write((const uint8_t *)response.c_str(), response.length());
    udp.endPacket();

    // 3 saniye sonra pompayı kapat
    delay(8000);
    digitalWrite(RELAY_PIN, HIGH); // Kapat (ters lojik)
    Serial.println("Pompa kapatıldı");

    // Pompa kapatıldı bildirimi
    response = "Pump stopped.";
    udp.beginPacket(hostIP, UDP_PORT);
    udp.write((const uint8_t *)response.c_str(), response.length());
    udp.endPacket();
  }
  else if (cmd == "PUMP:OFF")
  {
    digitalWrite(RELAY_PIN, HIGH); // Kapat (ters lojik)
    Serial.println("Pompa kapatıldı");

    // Pompa durumunu bildir
    String response = "Pump stopped.";
    udp.beginPacket(hostIP, UDP_PORT);
    udp.write((const uint8_t *)response.c_str(), response.length());
    udp.endPacket();
  }
}