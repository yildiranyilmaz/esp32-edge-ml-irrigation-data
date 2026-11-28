# ESP32-S3 Edge Machine Learning Adaptive Irrigation — Datasets & Firmware

This repository provides the experimental datasets, calibration records, closed-loop trial logs, agronomic plant outcomes, edge deployment benchmarks, ESP32-S3 firmware, and decoupled monitoring interface associated with the manuscript:

> **An IoT-Based Adaptive Irrigation System Using Edge Machine Learning Regression with XGBoost, Random Forest, and ANN for Continuous Water Duration Prediction**  
> Yıldıran Yılmaz (Recep Tayyip Erdoğan University) and Sheikh Mansoor (Universiti Brunei Darussalam)

## Repository Structure

```text
├── data/
│   ├── soil_calibration.csv              # 5-level x 3-rep gravimetric soil moisture calibration (R^2 = 0.9997)
│   ├── pump_calibration.csv              # 4-duration x 3-rep volumetric pump flow calibration (0.01476 +/- 0.00027 L/s)
│   ├── calibration_summary.json          # Calibration fit parameters
│   ├── dataset_training.csv              # 1,010 raw (1,000 clean) irrigation events over 50 days (5 pots)
│   ├── cleaning_report.json              # Sensor fault cleaning log (10 invalid rows removed; >3 SD retained)
│   ├── ml_cv_results.csv                 # 5-fold day-blocked GroupKFold CV per fold & random seed (6 models)
│   ├── ml_cv_summary.csv                 # GroupKFold CV summary (mean +/- SD)
│   ├── test_metrics_summary.csv          # Chronological held-out test set (n = 150) summary
│   ├── test_predictions_150.csv          # All 150 chronological test predictions across 6 models (Fig. 4)
│   ├── ablation_results.csv              # 4-subset XGBoost feature ablation (5-fold GroupKFold CV)
│   ├── model_comparison_stats.csv        # Paired Wilcoxon signed-rank tests & 1,000-resample bootstrap 95% CIs
│   ├── xgb_grid_search.csv               # 108-combination XGBoost hyperparameter grid search
│   ├── ann_arch_search.csv               # 9-combination ANN architecture & dropout search
│   ├── edge_benchmark.csv                # ESP32-S3 deployment profile (m2cgen, emlearn, TFLite Micro)
│   ├── esp32_serial_predictions_150.csv  # On-device predictions for all 150 test samples
│   ├── closedloop_events.csv             # 15-day closed-loop irrigation event log (133 events across 5 scenarios)
│   ├── closedloop_daily.csv              # 15-day daily metrics across n = 15 pots (225 pot-days)
│   ├── closedloop_timeseries_hourly.csv  # Hourly soil moisture readings across all 15 pots
│   ├── closedloop_error_log.csv          # 254 blocked transient sensor_NaN fault logs
│   ├── plant_outcomes.csv                # Day 0 & Day 15 sweet basil (Ocimum basilicum) agronomic metrics & WUE
│   ├── summary_table.csv                 # Consolidated 15-day scenario summary (Table VI)
│   ├── stats_main_tests.csv              # Shapiro-Wilk, Levene, Welch ANOVA, Kruskal-Wallis, LMM convergence
│   ├── stats_pairwise.csv                # LMM, Games-Howell, and Dunn-Bonferroni pairwise contrasts
│   └── train_log.txt                     # Full model training and evaluation log
├── firmware/
│   ├── esp32_s3_irrigation.ino           # ESP32-S3 Arduino/C++ firmware (Wi-Fi credentials sanitized)
│   └── wiring_connections.txt            # Hardware pinout and wiring notes
└── monitoring_interface/                 # Optional host-PC web/voice monitoring interface (decoupled from control)
    ├── moisture_web_app.py
    ├── speechtotextgui2pompa.py
    ├── mic_receiver.py
    ├── yenisi.py
    ├── templates/
    └── static/
```

## Notes for Reviewers & Reproducibility
- All sensitive credentials (Wi-Fi SSID/password, API keys, service account JSON files) have been removed or replaced with placeholders (`YOUR_WIFI_SSID`, `YOUR_WIFI_PASSWORD`, `YOUR_API_KEY`).
- The host-PC conversational monitoring interface (Ollama `Phi-3 Mini`, 3.8B) is strictly decoupled from the ESP32-S3 autonomous irrigation control loop and is excluded from the edge node energy budget.
