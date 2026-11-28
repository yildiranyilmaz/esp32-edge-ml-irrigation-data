// Dashboard for Moisture Monitoring System
// Interactive elements, real-time updates, and chart visualizations

document.addEventListener('DOMContentLoaded', function() {
    // DOM Elements
    const moistureGaugeValue = document.getElementById('moisture-gauge-value');
    const gaugeFill = document.getElementById('gauge-fill');
    const moistureStatus = document.getElementById('moisture-status');
    const lastUpdate = document.getElementById('last-update');
    const detailedStatus = document.getElementById('detailed-status');
    const connectionStatus = document.getElementById('connection-status');
    const pumpStatus = document.getElementById('pump-status');
    const pumpOnBtn = document.getElementById('pump-on-btn');
    const pumpOffBtn = document.getElementById('pump-off-btn');
    const refreshBtn = document.getElementById('refresh-btn');
    const activationsList = document.getElementById('activations-list');
    const toastContainer = document.getElementById('toast-container');
    const alertModal = document.getElementById('alert-modal');
    const modalTitle = document.getElementById('modal-title');
    const modalBody = document.getElementById('modal-body');
    
    // Chart elements
    let moistureChart = null;
    
    // Data refresh intervals
    const REFRESH_INTERVAL = 5000; // 5 seconds
    let refreshInterval;
    
    // Initialize application
    initApp();
    
    // ===== INITIALIZATION =====
    function initApp() {
        // Load initial data
        loadCurrentData();
        loadMoistureHistory();
        loadActivationHistory();
        
        // Set up event listeners
        setupEventListeners();
        
        // Set up refresh interval
        startRefreshInterval();
    }
    
    function setupEventListeners() {
        // Pump control buttons
        pumpOnBtn.addEventListener('click', () => controlPump('on'));
        pumpOffBtn.addEventListener('click', () => controlPump('off'));
        
        // Refresh button
        refreshBtn.addEventListener('click', refreshAllData);
        
        // Modal close buttons
        document.querySelectorAll('.close-modal').forEach(btn => {
            btn.addEventListener('click', () => {
                alertModal.classList.remove('active');
            });
        });
    }
    
    function startRefreshInterval() {
        refreshInterval = setInterval(loadCurrentData, REFRESH_INTERVAL);
    }
    
    // ===== DATA LOADING =====
    function loadCurrentData() {
        fetch('/api/current_data')
            .then(response => response.json())
            .then(data => {
                updateMoistureDisplay(data);
                updateStatusDisplay(data);
            })
            .catch(error => {
                // Remove error message notification as requested
                console.error('Error fetching current data:', error);
            });
    }
    
    function loadMoistureHistory() {
        fetch('/api/moisture_history')
            .then(response => response.json())
            .then(data => {
                updateMoistureChart(data);
            })
            .catch(error => {
                // Remove error message notification as requested
                console.error('Error fetching moisture history:', error);
            });
    }
    
    function loadActivationHistory() {
        fetch('/api/manual_activations')
            .then(response => response.json())
            .then(data => {
                updateActivationsList(data);
            })
            .catch(error => {
                // Remove error message notification as requested
                console.error('Error fetching activation history:', error);
            });
    }
    
    function refreshAllData() {
        showToast('Refreshing', 'Updating all dashboard data...', 'info');
        // Request a new moisture reading
        fetch('/api/request_moisture', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            }
        }).then(() => {
            // Allow some time for the sensor to read and update
            setTimeout(() => {
                loadCurrentData();
                loadMoistureHistory();
                loadActivationHistory();
            }, 1000);
        }).catch(error => {
            // Remove error message notification as requested
            console.error('Error requesting moisture reading:', error);
        });
    }
    
    // ===== DISPLAY UPDATES =====
    function updateMoistureDisplay(data) {
        // Update gauge value
        if (data.moisture_status === 'unknown') {
            moistureGaugeValue.textContent = '--';
        } else {
            moistureGaugeValue.textContent = data.moisture + '%';
        }
        
        // Update gauge fill (rotate between 0 and 180 degrees based on moisture level)
        let rotationDegree = 180 - (data.moisture * 1.8);
        if (data.moisture_status === 'unknown') {
            rotationDegree = 180; // Empty for unknown
        }
        gaugeFill.style.transform = `rotate(${rotationDegree}deg)`;
        
        // Update status label
        moistureStatus.textContent = formatMoistureStatus(data.moisture_status);
        moistureStatus.className = 'gauge-status ' + data.moisture_status;
        
        // Update last update time
        if (data.last_update) {
            const updateTime = new Date(data.last_update);
            lastUpdate.textContent = `Last update: ${formatTime(updateTime)}`;
        } else {
            lastUpdate.textContent = 'Last update: Never';
        }
    }
    
    function updateStatusDisplay(data) {
        // Update connection status
        if (data.connected) {
            connectionStatus.innerHTML = '<i class="fas fa-wifi"></i><span>Connected</span>';
            connectionStatus.style.color = 'var(--secondary-color)';
        } else {
            connectionStatus.innerHTML = '<i class="fas fa-wifi"></i><span>Not Connected</span>';
            connectionStatus.style.color = 'var(--danger-color)';
        }
        
        // Update pump status
        if (data.pump_status) {
            pumpStatus.innerHTML = '<i class="fas fa-tint"></i><span>Pump: Running</span>';
            pumpStatus.style.color = 'var(--primary-color)';
        } else {
            pumpStatus.innerHTML = '<i class="fas fa-tint"></i><span>Pump: Off</span>';
            pumpStatus.style.color = '';
        }
        
        // Update detailed status
        if (!data.connected) {
            detailedStatus.textContent = 'ESP32 device is not connected. Check your hardware connection.';
        } else if (data.moisture_status === 'unknown') {
            detailedStatus.textContent = 'The system is connected but no recent moisture readings are available.';
        } else {
            let statusMessage = `Soil moisture is currently at ${data.moisture}%, which is `;
            
            switch (data.moisture_status) {
                case 'critical':
                    statusMessage += 'critically low. Immediate watering is recommended.';
                    break;
                case 'low':
                    statusMessage += 'low. Consider watering soon.';
                    break;
                case 'normal':
                    statusMessage += 'at a normal level. No action required at this time.';
                    break;
                case 'high':
                    statusMessage += 'high. The soil is well-watered.';
                    break;
                default:
                    statusMessage += 'being monitored.';
            }
            
            if (data.pump_status) {
                statusMessage += ' The pump is currently running.';
            }
            
            detailedStatus.textContent = statusMessage;
        }
        
        // Update button states based on connection and pump status
        pumpOnBtn.disabled = !data.connected || data.pump_status;
        pumpOffBtn.disabled = !data.connected || !data.pump_status;
    }
    
    function updateMoistureChart(data) {
        // Format data for Chart.js
        const labels = data.map(item => item.date);
        const values = data.map(item => item.value);
        
        // Create or update chart
        const ctx = document.getElementById('moisture-chart').getContext('2d');
        
        if (moistureChart) {
            // Update existing chart
            moistureChart.data.labels = labels;
            moistureChart.data.datasets[0].data = values;
            moistureChart.update();
        } else {
            // Create new chart
            moistureChart = new Chart(ctx, {
                type: 'line',
                data: {
                    labels: labels,
                    datasets: [{
                        label: 'Soil Moisture (%)',
                        data: values,
                        backgroundColor: 'rgba(52, 152, 219, 0.2)',
                        borderColor: 'rgba(52, 152, 219, 1)',
                        borderWidth: 2,
                        tension: 0.3,
                        pointBackgroundColor: 'rgba(52, 152, 219, 1)',
                        pointRadius: 4,
                        pointHoverRadius: 6
                    }]
                },
                options: {
                    responsive: true,
                    maintainAspectRatio: false,
                    plugins: {
                        legend: {
                            display: true,
                            position: 'top'
                        },
                        tooltip: {
                            mode: 'index',
                            intersect: false
                        }
                    },
                    scales: {
                        y: {
                            beginAtZero: true,
                            max: 100,
                            ticks: {
                                stepSize: 10
                            },
                            grid: {
                                color: 'rgba(0, 0, 0, 0.05)'
                            }
                        },
                        x: {
                            grid: {
                                display: false
                            }
                        }
                    }
                }
            });
        }
        
        // Add threshold line for critical level (30%)
        if (moistureChart.options.plugins.annotation) {
            moistureChart.options.plugins.annotation.annotations.criticalLine.value = 30;
        } else {
            moistureChart.options.plugins = moistureChart.options.plugins || {};
            moistureChart.options.plugins.annotation = {
                annotations: {
                    criticalLine: {
                        type: 'line',
                        yMin: 30,
                        yMax: 30,
                        borderColor: 'rgb(231, 76, 60)',
                        borderWidth: 2,
                        borderDash: [5, 5],
                        label: {
                            enabled: true,
                            content: 'Critical Level (30%)',
                            position: 'start'
                        }
                    }
                }
            };
        }
        
        moistureChart.update();
    }
    
    function updateActivationsList(data) {
        // Sort activations by timestamp, newest first
        const sortedActivations = [...data].sort((a, b) => b.timestamp - a.timestamp);
        
        // Clear current list
        activationsList.innerHTML = '';
        
        if (sortedActivations.length === 0) {
            activationsList.innerHTML = '<div class="loading-message">No pump activations recorded yet.</div>';
            return;
        }
        
        // Add each activation to the list
        sortedActivations.forEach(activation => {
            const item = document.createElement('div');
            item.className = 'activation-item';
            
            const actionText = activation.action === 'on' ? 'Pump Started' : 'Pump Stopped';
            const moistureText = activation.moisture ? ` at ${activation.moisture}% moisture` : '';
            
            item.innerHTML = `
                <div class="activation-info">
                    <div class="activation-time">${activation.date}</div>
                    <div class="activation-details">${actionText}${moistureText}</div>
                </div>
                <div class="activation-badge ${activation.action}">${activation.action.toUpperCase()}</div>
            `;
            
            activationsList.appendChild(item);
        });
    }
    
    // ===== ACTIONS =====
    function controlPump(action) {
        // Disable buttons during action
        pumpOnBtn.disabled = true;
        pumpOffBtn.disabled = true;
        
        fetch('/api/pump_control', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json'
            },
            body: JSON.stringify({ action: action })
        })
        .then(response => response.json())
        .then(data => {
            if (data.status === 'success') {
                showToast(`Pump ${action === 'on' ? 'Started' : 'Stopped'}`, data.message, 'success');
                // Refresh data after a brief delay
                setTimeout(loadCurrentData, 500);
                // Also refresh activation history
                setTimeout(loadActivationHistory, 1000);
            } else {
                // Remove error message notification as requested
                console.error('Pump control error:', data.message);
            }
        })
        .catch(error => {
            // Remove error message notification as requested
            console.error(`Error controlling pump (${action}):`, error);
        })
        .finally(() => {
            // Re-enable buttons
            setTimeout(() => {
                pumpOnBtn.disabled = false;
                pumpOffBtn.disabled = false;
            }, 1000);
        });
    }
    
    // ===== UTILITIES =====
    function formatMoistureStatus(status) {
        switch (status) {
            case 'critical': return 'Critical';
            case 'low': return 'Low';
            case 'normal': return 'Normal';
            case 'high': return 'High';
            case 'unknown': return 'Unknown';
            default: return status;
        }
    }
    
    function formatTime(date) {
        // Check if date is valid
        if (!(date instanceof Date) || isNaN(date)) {
            return 'Unknown';
        }
        
        // Get hours and minutes with leading zeros
        const hours = date.getHours().toString().padStart(2, '0');
        const minutes = date.getMinutes().toString().padStart(2, '0');
        const seconds = date.getSeconds().toString().padStart(2, '0');
        
        return `${hours}:${minutes}:${seconds}`;
    }
    
    function showToast(title, message, type = 'info') {
        const toast = document.createElement('div');
        toast.className = `toast ${type}`;
        
        toast.innerHTML = `
            <div class="toast-content">
                <div class="toast-title">${title}</div>
                <div class="toast-message">${message}</div>
            </div>
        `;
        
        toastContainer.appendChild(toast);
        
        // Auto-remove after 5 seconds
        setTimeout(() => {
            toast.style.opacity = '0';
            setTimeout(() => {
                toast.remove();
            }, 300);
        }, 5000);
    }
    
    function showAlert(title, message) {
        modalTitle.textContent = title;
        modalBody.textContent = message;
        alertModal.classList.add('active');
    }
}); 