import cv2
import time
import numpy as np
from datetime import datetime, timedelta
from ultralytics import YOLO
from collections import deque, defaultdict
import logging
import json
import os
import openpyxl
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
import threading
from flask import Flask, Response, render_template_string, jsonify, request
import io

# 🔹 3 ZONALI KONFIGURATSIYA
CONFIG = {
    'model_path': "yolov8n.pt",
    'rtsp_url': "rtsp://live:live2025+@10.147.1.111:554/Streaming/Channels/102",
    'classes': [2, 3, 5, 7],  # car, motorcycle, bus, truck
    
    # 🎯 TRACKING SOZLAMALARI
    'tracking_history': 20,
    'max_tracked_ids': 500,
    'id_timeout': 5.0,
    'min_detections': 3,
    
    # 🔧 KAMERA SOZLAMALARI
    'reconnect_delay': 3,
    'max_reconnect_attempts': 10,
    'buffer_size': 1,
    
    # 🎨 DETECTION SOZLAMALARI
    'conf_threshold': 0.6,
    'iou_threshold': 0.5,
    'max_det': 100,
    
    # 📊 EXCEL SOZLAMALARI
    'excel_file': "traffic_statistics.xlsx",
    'report_intervals': [1, 3, 24],
    'backup_interval': 3600,
    'backup_folder': "backups",
    
    # 📝 LOG SOZLAMALARI
    'log_file': "traffic_monitor.log",
    'config_file': "config.json",
    
    # 🎯 3 TA ZONA
    'zones': {
        'chapga': [],    # CHAPGA ZONASI
        'togri': [],     # TO'G'RI ZONASI  
        'onga': []       # O'NGA ZONASI
    },
    'zone_colors': {
        'chapga': (255, 0, 0),     # Qizil - CHAPGA
        'togri': (0, 0, 255),      # Ko'k - TO'G'RI
        'onga': (0, 255, 0)        # Yashil - O'NGA
    },
    'zone_names': {
        'chapga': "CHAPGA ZONASI",
        'togri': "TO'G'RI ZONASI",
        'onga': "O'NGA ZONASI"
    },
    
    # 🌐 SERVER SOZLAMALARI
    'host': '0.0.0.0',
    'port': 5000,
    'debug': False
}

# 🔹 LOGGING
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('traffic_monitor.log', encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# Flask app
app = Flask(__name__)

class VehicleTracker:
    """Transport kuzatuv klassi"""
    
    def __init__(self, vehicle_id, initial_position, class_id, timestamp):
        self.id = vehicle_id
        self.class_id = class_id
        self.positions = deque(maxlen=CONFIG['tracking_history'])
        self.positions.append(initial_position)
        self.first_seen = timestamp
        self.last_seen = timestamp
        self.detection_count = 1
        
        # Zona holatlari
        self.current_zone = None
        self.visited_zones = set()
        self.is_counted = False
        self.active = True
        
    def update(self, position, timestamp):
        self.positions.append(position)
        self.last_seen = timestamp
        self.detection_count += 1
        
    def get_center_position(self):
        if self.positions:
            return self.positions[-1]
        return None
    
    def is_valid(self):
        return self.detection_count >= CONFIG['min_detections']

class ExcelReporter:
    """Excel hisobot klassi"""
    
    def __init__(self, excel_file):
        self.excel_file = excel_file
        self.backup_folder = CONFIG['backup_folder']
        self.last_report_time = {1: None, 3: None, 24: None}
        self.hourly_data = []
        self.lock = threading.Lock()
        
        os.makedirs(self.backup_folder, exist_ok=True)
        self.initialize_excel()
    
    def initialize_excel(self):
        """Excel faylni yaratish"""
        try:
            if not os.path.exists(self.excel_file):
                wb = Workbook()
                
                # Asosiy hisobot
                ws = wb.active
                ws.title = "Traffic_Statistics"
                ws['A1'] = "Vaqt"
                ws['B1'] = "Chapga"
                ws['C1'] = "To'g'ri"
                ws['D1'] = "O'nga"
                ws['E1'] = "Jami"
                ws['F1'] = "Avtomobil"
                ws['G1'] = "Mototsikl"
                ws['H1'] = "Avtobus"
                ws['I1'] = "Yuk Mashina"
                
                wb.save(self.excel_file)
                logger.info("✅ Excel fayli yaratildi")
                
        except Exception as e:
            logger.error(f"❌ Excel yaratishda xatolik: {e}")
    
    def add_hourly_data(self, counts_data, vehicle_types=None):
        """Soatlik ma'lumot qo'shish"""
        with self.lock:
            try:
                current_time = datetime.now()
                total = sum(counts_data.values())
                
                # Excel ga yozish
                wb = openpyxl.load_workbook(self.excel_file)
                ws = wb.active
                
                row = ws.max_row + 1
                ws.cell(row, 1, current_time.strftime("%Y-%m-%d %H:%M:%S"))
                ws.cell(row, 2, counts_data.get('chapga', 0))
                ws.cell(row, 3, counts_data.get('togri', 0))
                ws.cell(row, 4, counts_data.get('onga', 0))
                ws.cell(row, 5, total)
                
                # Transport turlari
                if vehicle_types:
                    ws.cell(row, 6, vehicle_types.get('Avtomobil', 0))
                    ws.cell(row, 7, vehicle_types.get('Mototsikl', 0))
                    ws.cell(row, 8, vehicle_types.get('Avtobus', 0))
                    ws.cell(row, 9, vehicle_types.get('Yuk Mashina', 0))
                
                wb.save(self.excel_file)
                logger.info(f"✅ Excel yangilandi: Jami={total}")
                
            except Exception as e:
                logger.error(f"❌ Excel yozishda xatolik: {e}")

class TrafficMonitor:
    """Asosiy monitoring klassi"""
    
    def __init__(self, config):
        self.config = config
        self.model = None
        self.cap = None
        self.counts = {'chapga': 0, 'togri': 0, 'onga': 0}
        self.vehicle_types = {'Avtomobil': 0, 'Mototsikl': 0, 'Avtobus': 0, 'Yuk Mashina': 0}
        self.trackers = {}
        self.frame_count = 0
        self.fps = 0
        self.fps_time = time.time()
        self.last_hourly_save = time.time()
        self.last_excel_save = time.time()
        self.current_frame = None
        self.frame_lock = threading.Lock()
        
        # Zonalarni yuklash
        self.zones = {}
        self.load_zones_from_config()
        
        self.running = False
        self.excel_reporter = ExcelReporter(config['excel_file'])
    
    def load_zones_from_config(self):
        try:
            if os.path.exists(self.config['config_file']):
                with open(self.config['config_file'], 'r', encoding='utf-8') as f:
                    saved_config = json.load(f)
                    self.config['zones'] = saved_config.get('zones', {})
                    logger.info("✅ Zonalar yuklandi")
        except Exception as e:
            logger.warning(f"⚠️ Konfiguratsiya yuklanmadi: {e}")
        
        for zone_name, points in self.config['zones'].items():
            if len(points) >= 3:
                self.zones[zone_name] = np.array(points, dtype=np.int32)
    
    def point_in_polygon(self, point, polygon):
        try:
            return cv2.pointPolygonTest(polygon, point, False) >= 0
        except:
            return False
    
    def check_zone_entering(self, tracker):
        current_pos = tracker.get_center_position()
        if current_pos is None:
            return None
        
        for zone_name, polygon in self.zones.items():
            if self.point_in_polygon(current_pos, polygon):
                return zone_name
        return None
    
    def get_class_name(self, class_id):
        class_names = {2: "Avtomobil", 3: "Mototsikl", 5: "Avtobus", 7: "Yuk Mashina"}
        return class_names.get(class_id, "Noma'lum")
    
    def initialize_model(self):
        logger.info("🔄 Model yuklanmoqda...")
        try:
            self.model = YOLO(self.config['model_path'])
            logger.info("✅ Model yuklandi")
            return True
        except Exception as e:
            logger.error(f"❌ Model xatolik: {e}")
            return False
    
    def connect_camera(self):
        max_retries = self.config['max_reconnect_attempts']
        for attempt in range(max_retries):
            logger.info(f"🔄 Kamera ulanish ({attempt + 1}/{max_retries})...")
            try:
                self.cap = cv2.VideoCapture(self.config['rtsp_url'])
                self.cap.set(cv2.CAP_PROP_BUFFERSIZE, self.config['buffer_size'])
                
                ret, test_frame = self.cap.read()
                if ret and test_frame is not None:
                    logger.info("✅ Kamera ulandi")
                    return True
                else:
                    if self.cap:
                        self.cap.release()
            except Exception as e:
                logger.error(f"❌ Ulanish xatolik: {e}")
            
            time.sleep(self.config['reconnect_delay'])
        
        logger.error("❌ Kameraga ulanib bo'lmadi!")
        return False
    
    def draw_zone_info(self, frame):
        try:
            font = cv2.FONT_HERSHEY_SIMPLEX
            
            # Har bir zonani chizish
            for zone_name, polygon in self.zones.items():
                color = self.config['zone_colors'][zone_name]
                cv2.polylines(frame, [polygon], True, color, 3)
                
                center_x = np.mean(polygon[:, 0]).astype(int)
                center_y = np.mean(polygon[:, 1]).astype(int)
                cv2.putText(frame, zone_name.upper(), (center_x-40, center_y), 
                           font, 0.7, color, 2)
            
            # Statistika paneli
            cv2.rectangle(frame, (10, 10), (450, 220), (0, 0, 0), -1)
            cv2.rectangle(frame, (10, 10), (450, 220), (255, 255, 255), 2)
            
            cv2.putText(frame, "TRAFFIC MONITORING - WEB SERVER", 
                       (20, 40), font, 0.6, (255, 255, 255), 2)
            cv2.putText(frame, f"Chapga: {self.counts['chapga']}", 
                       (20, 75), font, 0.7, (255, 0, 0), 2)
            cv2.putText(frame, f"To'g'ri: {self.counts['togri']}", 
                       (20, 110), font, 0.7, (0, 0, 255), 2)
            cv2.putText(frame, f"O'nga: {self.counts['onga']}", 
                       (20, 145), font, 0.7, (0, 255, 0), 2)
            
            total = sum(self.counts.values())
            cv2.putText(frame, f"Jami: {total}", 
                       (20, 180), font, 0.7, (255, 255, 255), 2)
            cv2.putText(frame, f"FPS: {self.fps:.1f}", 
                       (20, 210), font, 0.6, (0, 255, 255), 2)
            
        except Exception as e:
            logger.error(f"Zona chizishda xatolik: {e}")
    
    def process_frame(self):
        try:
            ret, frame = self.cap.read()
            if not ret:
                logger.warning("⚠️ Frame o'qib bo'lmadi")
                return None
            
            frame = cv2.resize(frame, (1280, 720))
            
            # Zona va statistikani chizish
            self.draw_zone_info(frame)
            
            # Object detection va tracking
            results = self.model.track(
                frame,
                persist=True,
                classes=self.config['classes'],
                verbose=False,
                conf=self.config['conf_threshold'],
                iou=self.config['iou_threshold'],
                tracker="bytetrack.yaml"
            )
            
            if results[0].boxes is not None:
                boxes = results[0].boxes.xyxy.cpu().numpy()
                class_ids = results[0].boxes.cls.cpu().numpy()
                
                if results[0].boxes.id is not None:
                    ids = results[0].boxes.id.cpu().numpy()
                else:
                    ids = np.arange(len(boxes))
                
                current_time = time.time()
                
                for i, box in enumerate(boxes):
                    vehicle_id = int(ids[i])
                    class_id = int(class_ids[i])
                    
                    x1, y1, x2, y2 = box
                    cx, cy = int((x1 + x2) / 2), int((y1 + y2) / 2)
                    
                    if vehicle_id not in self.trackers:
                        self.trackers[vehicle_id] = VehicleTracker(
                            vehicle_id, (cx, cy), class_id, current_time
                        )
                        logger.info(f"🆕 Yangi transport: ID {vehicle_id}")
                    else:
                        self.trackers[vehicle_id].update((cx, cy), current_time)
                    
                    tracker = self.trackers[vehicle_id]
                    
                    if tracker.active:
                        self.check_vehicle_zone(tracker)
                    
                    # Chizish
                    color = (255, 255, 255)
                    if tracker.is_counted and tracker.current_zone:
                        color = self.config['zone_colors'][tracker.current_zone]
                    
                    cv2.rectangle(frame, (int(x1), int(y1)), (int(x2), int(y2)), color, 2)
                    
                    label = f"ID:{vehicle_id}"
                    if tracker.current_zone:
                        label += f" [{tracker.current_zone.upper()}]"
                    
                    cv2.putText(frame, label, (int(x1), int(y1) - 10),
                               cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 2)
                
                # Eski trackerlarni tozalash
                self.cleanup_old_trackers(current_time)
            
            # FPS yangilash
            self.update_fps()
            
            # Excel hisobot (har 5 minutda)
            current_time = time.time()
            if current_time - self.last_excel_save >= 300:  # 5 minut
                self.excel_reporter.add_hourly_data(self.counts, self.vehicle_types)
                self.last_excel_save = current_time
            
            # Frame ni saqlash
            with self.frame_lock:
                self.current_frame = frame
            
            return frame
            
        except Exception as e:
            logger.error(f"Frame qayta ishlashda xatolik: {e}")
            return None
    
    def check_vehicle_zone(self, tracker):
        try:
            if not tracker.active or not tracker.is_valid():
                return

            current_zone = self.check_zone_entering(tracker)
            
            if current_zone and current_zone not in tracker.visited_zones:
                tracker.current_zone = current_zone
                tracker.visited_zones.add(current_zone)
                tracker.is_counted = True
                tracker.active = False
                
                self.count_vehicle(tracker, current_zone)
                logger.info(f"🎯 ID {tracker.id} {current_zone.upper()} zonasiga kirdi")
                        
        except Exception as e:
            logger.error(f"Zona tekshiruvida xatolik: {e}")
    
    def count_vehicle(self, tracker, zone):
        try:
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            class_name = self.get_class_name(tracker.class_id)
            
            self.counts[zone] += 1
            self.vehicle_types[class_name] += 1
            
            message = f"{timestamp} | ID: {tracker.id} | Zona: {zone.upper()} | Tur: {class_name}"
            print(f"🚗 {message}")
            logger.info(message)
            
        except Exception as e:
            logger.error(f"Hisoblashda xatolik: {e}")
    
    def cleanup_old_trackers(self, current_time):
        try:
            timeout = self.config['id_timeout']
            to_remove = []
            
            for vehicle_id, tracker in self.trackers.items():
                if current_time - tracker.last_seen > timeout:
                    to_remove.append(vehicle_id)
            
            for vehicle_id in to_remove:
                del self.trackers[vehicle_id]
                    
        except Exception as e:
            logger.error(f"Tozalashda xatolik: {e}")
    
    def update_fps(self):
        self.frame_count += 1
        if self.frame_count >= self.config['fps_display_interval']:
            current_time = time.time()
            self.fps = self.frame_count / (current_time - self.fps_time)
            self.fps_time = current_time
            self.frame_count = 0
    
    def get_frame_bytes(self):
        with self.frame_lock:
            if self.current_frame is None:
                # Agar frame yo'q bo'lsa, qora ekran qaytar
                blank_frame = np.zeros((720, 1280, 3), dtype=np.uint8)
                cv2.putText(blank_frame, "Kamera ulanmagan yoki frame yo'q", 
                           (400, 360), cv2.FONT_HERSHEY_SIMPLEX, 1, (255, 255, 255), 2)
                ret, buffer = cv2.imencode('.jpg', blank_frame)
                return buffer.tobytes() if ret else None
            
            # Frame ni JPEG formatida encode qilish
            ret, buffer = cv2.imencode('.jpg', self.current_frame)
            if ret:
                return buffer.tobytes()
            return None
    
    def run(self):
        logger.info("🚀 3 ZONALI TRAFFIC MONITOR ISHGA TUSHMOQDA...")
        
        if not self.connect_camera():
            return False
        
        if not self.initialize_model():
            return False
        
        self.running = True
        
        def processing_loop():
            while self.running:
                self.process_frame()
                time.sleep(0.03)  # ~30 FPS
        
        self.processing_thread = threading.Thread(target=processing_loop)
        self.processing_thread.daemon = True
        self.processing_thread.start()
        
        logger.info("✅ TRACKING BOSHLANDI!")
        return True

# Global monitor obyekti
monitor = TrafficMonitor(CONFIG)

# HTML Template
HTML_TEMPLATE = """
<!DOCTYPE html>
<html>
<head>
    <title>3 Zonali Traffic Monitoring</title>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <style>
        body {
            font-family: Arial, sans-serif;
            margin: 0;
            padding: 20px;
            background: #f0f2f5;
        }
        .container {
            max-width: 1400px;
            margin: 0 auto;
        }
        .header {
            text-align: center;
            margin-bottom: 30px;
            background: white;
            padding: 20px;
            border-radius: 10px;
            box-shadow: 0 2px 10px rgba(0,0,0,0.1);
        }
        .stats-container {
            display: flex;
            justify-content: space-between;
            margin-bottom: 20px;
            flex-wrap: wrap;
        }
        .stat-card {
            background: white;
            padding: 20px;
            border-radius: 10px;
            box-shadow: 0 2px 10px rgba(0,0,0,0.1);
            text-align: center;
            flex: 1;
            margin: 10px;
            min-width: 200px;
        }
        .stat-number {
            font-size: 2.5em;
            font-weight: bold;
            margin: 10px 0;
        }
        .chapga { color: #ff4444; }
        .togri { color: #4444ff; }
        .onga { color: #44ff44; }
        .total { color: #333; }
        .video-container {
            background: white;
            padding: 20px;
            border-radius: 10px;
            box-shadow: 0 2px 10px rgba(0,0,0,0.1);
            text-align: center;
            margin-bottom: 20px;
        }
        .video-frame {
            max-width: 100%;
            max-height: 600px;
            border: 2px solid #ddd;
            border-radius: 5px;
        }
        .controls {
            text-align: center;
            margin: 20px 0;
        }
        .btn {
            background: #007bff;
            color: white;
            border: none;
            padding: 10px 20px;
            margin: 5px;
            border-radius: 5px;
            cursor: pointer;
            font-size: 16px;
        }
        .btn:hover {
            background: #0056b3;
        }
        .btn-reset {
            background: #dc3545;
        }
        .btn-reset:hover {
            background: #c82333;
        }
        .last-update {
            text-align: center;
            color: #666;
            margin-top: 20px;
            background: white;
            padding: 15px;
            border-radius: 10px;
            box-shadow: 0 2px 10px rgba(0,0,0,0.1);
        }
        .status {
            padding: 10px;
            border-radius: 5px;
            margin: 10px 0;
            text-align: center;
        }
        .status-online {
            background: #d4edda;
            color: #155724;
            border: 1px solid #c3e6cb;
        }
        .status-offline {
            background: #f8d7da;
            color: #721c24;
            border: 1px solid #f5c6cb;
        }
    </style>
</head>
<body>
    <div class="container">
        <div class="header">
            <h1>🚗 3 Zonali Traffic Monitoring</h1>
            <p>Real-time transport monitoring tizimi</p>
            <div class="status status-online" id="status">
                ✅ Sistema faol - Monitoring davom etmoqda
            </div>
        </div>
        
        <div class="stats-container">
            <div class="stat-card">
                <h3>🔴 CHAPGA</h3>
                <div class="stat-number chapga" id="chapga-count">0</div>
                <p>Chapga burilgan transportlar</p>
            </div>
            <div class="stat-card">
                <h3>🔵 TO'G'RI</h3>
                <div class="stat-number togri" id="togri-count">0</div>
                <p>To'g'ri ketgan transportlar</p>
            </div>
            <div class="stat-card">
                <h3>🟢 O'NGA</h3>
                <div class="stat-number onga" id="onga-count">0</div>
                <p>O'nga burilgan transportlar</p>
            </div>
            <div class="stat-card">
                <h3>📊 JAMI</h3>
                <div class="stat-number total" id="total-count">0</div>
                <p>Barcha transportlar</p>
            </div>
        </div>
        
        <div class="video-container">
            <h3>📹 Real-time Monitoring</h3>
            <img src="/video_feed" class="video-frame" id="video">
        </div>
        
        <div class="controls">
            <button class="btn" onclick="resetCounts()">🔄 Hisoblarni Nolga Tushirish</button>
            <button class="btn" onclick="refreshStats()">🔄 Statistika Yangilash</button>
            <button class="btn btn-reset" onclick="exportExcel()">📊 Excel Hisobot</button>
        </div>
        
        <div class="last-update">
            <p>Oxirgi yangilanish: <span id="last-update">-</span></p>
            <p>FPS: <span id="fps">0</span> | Faol transportlar: <span id="active-vehicles">0</span></p>
        </div>
    </div>

    <script>
        function updateStats(data) {
            document.getElementById('chapga-count').textContent = data.chapga;
            document.getElementById('togri-count').textContent = data.togri;
            document.getElementById('onga-count').textContent = data.onga;
            document.getElementById('total-count').textContent = data.total;
            document.getElementById('fps').textContent = data.fps.toFixed(1);
            document.getElementById('active-vehicles').textContent = data.active_trackers;
            document.getElementById('last-update').textContent = new Date().toLocaleString();
        }
        
        function refreshStats() {
            fetch('/api/stats')
                .then(response => response.json())
                .then(data => updateStats(data))
                .catch(error => {
                    console.error('Xatolik:', error);
                    document.getElementById('status').className = 'status status-offline';
                    document.getElementById('status').textContent = '❌ Server bilan aloqa uzildi';
                });
        }
        
        function resetCounts() {
            if(confirm('Hisoblarni nolga tushirishni xohlaysizmi?')) {
                fetch('/api/reset', { method: 'POST' })
                    .then(response => response.json())
                    .then(data => {
                        if(data.success) {
                            updateStats(data.stats);
                            alert('Hisoblar nolga tushirildi!');
                        }
                    });
            }
        }
        
        function exportExcel() {
            fetch('/api/export_excel')
                .then(response => response.json())
                .then(data => {
                    if(data.success) {
                        alert('Excel hisobot yaratildi: ' + data.file);
                    } else {
                        alert('Xatolik: ' + data.error);
                    }
                });
        }
        
        // Har 2 sekundda statistika yangilash
        setInterval(refreshStats, 2000);
        
        // Dastlabki yangilash
        refreshStats();
        
        // Video yuklanish xatosi
        document.getElementById('video').onerror = function() {
            document.getElementById('status').className = 'status status-offline';
            document.getElementById('status').textContent = '❌ Video oqimi uzildi';
        };
    </script>
</body>
</html>
"""

# Flask Routes
@app.route('/')
def index():
    return render_template_string(HTML_TEMPLATE)

@app.route('/video_feed')
def video_feed():
    def generate():
        while True:
            frame_bytes = monitor.get_frame_bytes()
            if frame_bytes:
                yield (b'--frame\r\n'
                       b'Content-Type: image/jpeg\r\n\r\n' + frame_bytes + b'\r\n')
            time.sleep(0.03)
    
    return Response(generate(), mimetype='multipart/x-mixed-replace; boundary=frame')

@app.route('/api/stats')
def api_stats():
    stats = {
        'chapga': monitor.counts['chapga'],
        'togri': monitor.counts['togri'],
        'onga': monitor.counts['onga'],
        'total': sum(monitor.counts.values()),
        'fps': monitor.fps,
        'active_trackers': len([t for t in monitor.trackers.values() if t.active])
    }
    return jsonify(stats)

@app.route('/api/reset', methods=['POST'])
def api_reset():
    monitor.counts = {'chapga': 0, 'togri': 0, 'onga': 0}
    monitor.vehicle_types = {'Avtomobil': 0, 'Mototsikl': 0, 'Avtobus': 0, 'Yuk Mashina': 0}
    monitor.trackers.clear()
    logger.info("🔄 Hisoblar veb orqali nolga tushirildi")
    
    return jsonify({
        'success': True,
        'stats': {
            'chapga': 0,
            'togri': 0,
            'onga': 0,
            'total': 0,
            'fps': monitor.fps,
            'active_trackers': 0
        }
    })

@app.route('/api/export_excel')
def api_export_excel():
    try:
        monitor.excel_reporter.add_hourly_data(monitor.counts, monitor.vehicle_types)
        return jsonify({
            'success': True,
            'file': CONFIG['excel_file'],
            'message': 'Excel hisobot yaratildi'
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'error': str(e)
        })

if __name__ == "__main__":
    # Monitoringni ishga tushirish
    if monitor.run():
        logger.info(f"🌐 Web server {CONFIG['host']}:{CONFIG['port']} da ishga tushmoqda...")
        print(f"\n🌐 SERVER ISHGA TUSHDI!")
        print(f"📊 Web Dashboard: http://localhost:{CONFIG['port']}")
        print(f"📹 Video Stream: http://localhost:{CONFIG['port']}/video_feed")
        print(f"📈 API Stats: http://localhost:{CONFIG['port']}/api/stats")
        print("\n⏹️ To'xtatish uchun: Ctrl+C")
        
        app.run(
            host=CONFIG['host'],
            port=CONFIG['port'],
            debug=CONFIG['debug'],
            threaded=True
        )
    else:
        logger.error("❌ Monitoring ishga tushirilmadi!")