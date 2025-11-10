from flask import Flask, render_template, Response, jsonify
import cv2
from ultralytics import YOLO
import numpy as np
import time
from datetime import datetime
import os
import traffic_monitoring.app.static.yo_direction as yo_direction 

app = Flask(__name__)

# YOLO modelini yuklash (sizda mavjud yolov8n.pt dan foydalanish)
model_path = '../yolov8n.pt'  # Yuqori papkadagi model
if os.path.exists(model_path):
    model = YOLO(model_path)
    print("✅ YOLO model loaded successfully from local file!")
else:
    try:
        model = YOLO('yolov8n.pt')
        print("✅ YOLO model downloaded successfully!")
    except Exception as e:
        print(f"❌ Error loading YOLO model: {e}")
        model = None

# Transport hisoblagichlari
vehicle_count = {
    'car': 0,
    'truck': 0,
    'bus': 0,
    'motorcycle': 0
}
total_vehicles = 0

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/stats')
def get_stats():
    return jsonify({
        'vehicle_count': vehicle_count,
        'total_vehicles': total_vehicles,
        'timestamp': datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    })

def generate_frames():
    global vehicle_count, total_vehicles
    
    if model is None:
        # Agar model yuklanmagan bo'lsa
        while True:
            frame = np.ones((480, 640, 3), dtype=np.uint8) * 255
            cv2.putText(frame, "YOLO MODEL NOT LOADED", (50, 240), 
                       cv2.FONT_HERSHEY_SIMPLEX, 1, (0,0,255), 2)
            ret, buffer = cv2.imencode('.jpg', frame)
            frame_bytes = buffer.tobytes()
            yield (b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + frame_bytes + b'\r\n')
            time.sleep(0.1)
    
    # Kamerani ochish
    cap = cv2.VideoCapture(0)
    
    if not cap.isOpened():
        # Test rejim
        while True:
            frame = np.ones((480, 640, 3), dtype=np.uint8) * 255
            cv2.putText(frame, "CAMERA NOT AVAILABLE", (50, 240), 
                       cv2.FONT_HERSHEY_SIMPLEX, 1, (0,0,255), 2)
            ret, buffer = cv2.imencode('.jpg', frame)
            frame_bytes = buffer.tobytes()
            yield (b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + frame_bytes + b'\r\n')
            time.sleep(0.1)
    
    while True:
        success, frame = cap.read()
        if not success:
            break
        
        # YOLO bilan obyektlarni aniqlash
        results = model(frame)
        
        # Transportlarni hisoblash
        current_count = {'car': 0, 'truck': 0, 'bus': 0, 'motorcycle': 0}
        
        for result in results:
            for box in result.boxes:
                class_id = int(box.cls[0])
                class_name = model.names[class_id]
                if class_name in current_count:
                    current_count[class_name] += 1
        
        # Umumiy hisobni yangilash
        for vehicle_type in current_count:
            if current_count[vehicle_type] > 0:
                vehicle_count[vehicle_type] += current_count[vehicle_type]
                total_vehicles += current_count[vehicle_type]
        
        # Natijalarni chizish
        annotated_frame = results[0].plot()
        
        # Statistikani ekranga chiqarish
        y_offset = 30
        for vehicle, count in current_count.items():
            cv2.putText(annotated_frame, f"{vehicle}: {count}", 
                       (10, y_offset), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0,255,0), 2)
            y_offset += 25
        
        cv2.putText(annotated_frame, f"Total: {total_vehicles}", 
                   (10, y_offset), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255,0,0), 2)
        
        # Frame ni yuborish
        ret, buffer = cv2.imencode('.jpg', annotated_frame)
        frame_bytes = buffer.tobytes()
        yield (b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + frame_bytes + b'\r\n')

@app.route('/video_feed')
def video_feed():
    return Response(generate_frames(), mimetype='multipart/x-mixed-replace; boundary=frame')

if __name__ == '__main__':
    print("🚦 Traffic Monitoring System starting...")
    print("🌐 Open http://localhost:5000 in your browser")
    app.run(debug=True, host='0.0.0.0', port=5000)