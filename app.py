from flask import Flask, render_template, Response, request, jsonify
import cv2
import torch
import base64
import numpy as np
from PIL import Image
import os
import threading
import time
import mysql.connector
from mysql.connector import Error
import secrets
from datetime import datetime
import qrcode
from io import BytesIO
import requests
import random
import string
from collections import Counter
from datetime import timedelta
from flask import jsonify
import re


# === YOLO & TrOCR ===
from ultralytics import YOLO
from transformers import VisionEncoderDecoderModel, TrOCRProcessor

app = Flask(__name__)

# ========== DATABASE CONFIGURATION ==========
DB_CONFIG = {
    'host': 'localhost',
    'database': 'platedetect_db',
    'user': 'root',  # Sesuaikan dengan user MySQL Anda
    'password': '',  # Sesuaikan dengan password MySQL Anda
    'port': 3306,
    'charset': 'utf8mb4',
    'collation': 'utf8mb4_general_ci'
}

# ========== GLOBAL VARIABLES ==========
camera = None
camera_lock = threading.Lock()

# ========== LOAD MODEL SEKALI SAJA ==========
yolo_model = None
ocr_model = None
processor = None

def get_db_connection():
    """Membuat koneksi ke database MySQL"""
    try:
        connection = mysql.connector.connect(**DB_CONFIG)
        if connection.is_connected():
            return connection
    except Error as e:
        print(f"Error connecting to MySQL: {e}")
        return None

# QR Settlements
def create_qr_token():
    """Generate unique QR token"""
    return f"QR-{secrets.token_hex(6).upper()}"

## String Transformer
def transform(msg, key):
    n, key = len(key), list(key)
    def transpose(matrix):
        return [''.join(sub) for sub in zip(*matrix)]
    grid = [msg[i:i+n] for i in range(0, len(msg), n)]
    gridt = transpose(grid)
    temp = sorted(key)
    order = []
    for i in key:
        idx = temp.index(i)
        temp[idx] = None
        order.append(idx)
    decode = [gridt[i] for i in order]
    return ''.join(transpose(decode)).rstrip()

## Initialize Telegram Bot Token
TOKEN = transform('0554722749D3Dd:xAGA9Ll541w2zTP9VOwtrEN30    gajSSI', 'apikey2000')
URL = f'https://api.telegram.org/bot{TOKEN}/sendPhoto'

## Send QR code via Telegram
def send_qr(data, name, chat_id, timestamp):
    """Send QR code via Telegram"""
    try:
        # Create QR code
        qr = qrcode.QRCode(version=1, box_size=10, border=4)
        qr.add_data(data)
        qr.make(fit=True)
        
        # Create image from QR code
        qr_image = qr.make_image(fill_color="black", back_color="white")
        
        # Convert image to bytes
        image_buffer = BytesIO()
        qr_image.save(image_buffer, format='PNG')
        image_buffer.seek(0)
        
        # Send photo to Telegram
        files = {'photo': ('qr.png', image_buffer, 'image/png')}
        data_payload = {
            'chat_id': chat_id,
            'caption': 
                f"Selamat datang di Area Parkir GOR UNAIR Kampus C.\n"
                f"Gunakan kode QR diatas untuk keluar dari area parkiran.\n\n"
                f"Waktu kedatangan:\n"
                f"{timestamp}"
        }
        
        response = requests.post(URL, files=files, data=data_payload, timeout=10)
        return response.json()
    except Exception as e:
        print(f"Error sending QR via Telegram: {e}")
        return None

def log_activity(activity_type, plat_nomor, details):
    """Log aktivitas ke database"""
    connection = get_db_connection()
    if connection:
        try:
            cursor = connection.cursor()
            query = """INSERT INTO system_logs (activity_type, plat_nomor, details, timestamp) 
                      VALUES (%s, %s, %s, %s)"""
            values = (activity_type, plat_nomor, details, datetime.now())
            cursor.execute(query, values)
            connection.commit()
            print(f"Activity logged: {activity_type} - {plat_nomor}")
        except Error as e:
            print(f"Error logging activity: {e}")
        finally:
            cursor.close()
            connection.close()

def auto_save_detection(plat_nomor, confidence, bbox=None):
    """Otomatis simpan hasil deteksi ke database jika belum ada"""
    if not plat_nomor or plat_nomor in {'Plat tidak terdeteksi', 'Teks tidak dapat dibaca', 'Teks tidak terbaca'}:
        return False
        
    # Bersihkan plat nomor dari karakter aneh
    clean_plate = plat_nomor.strip().upper()
    
    # Regex pattern for Indonesian license plates (example: AB 1234 CD or B 1234 XYZ)
    # This pattern is a general example and might need adjustment based on specific requirements.
    # It allows for 1-2 letters, 1-4 numbers, and 0-3 letters at the end.
    plate_pattern = r"^[A-Z]{1,2}\s?\d{1,4}\s?[A-Z]{0,3}$"

    if not re.match(plate_pattern, clean_plate):
        print(f"Plat nomor '{clean_plate}' tidak sesuai format.")
        return False
        
    connection = get_db_connection()
    if not connection:
        print("Database connection failed")
        return False
    
    try:
        cursor = connection.cursor()
        
        # Cek apakah kendaraan sudah ada dan masih di dalam parkir
        check_query = """SELECT id FROM kendaraan_masuk 
                        WHERE plat_nomor = %s AND status_keluar = 0"""
        cursor.execute(check_query, (clean_plate,))
        existing = cursor.fetchone()
        
        if existing:
            print(f"Kendaraan {clean_plate} sudah dalam parkiran.")
            return False
         
        
        # Send QR code
        # Get user data from data_pengguna table
        user_query = "SELECT nama, chat_id FROM data_pengguna WHERE plat_nomor = %s"
        cursor.execute(user_query, (clean_plate,))
        user_data = cursor.fetchone()
        qr_token = create_qr_token()
        values = (clean_plate, qr_token, datetime.now(), 0)
        
        
        if user_data and user_data[1]:  # Check if chat_id exists
            # Send QR code via Telegram if chat_id exists
            send_qr(qr_token, user_data[0], user_data[1], values[2])
            print(f"QR code sent to {user_data[0]} via Telegram")
        else:
            print(f"Akun Telegram untuk plat {plat_nomor} tidak ditemukan di database.")
            return False

        # Insert new entry
        insert_query = """INSERT INTO kendaraan_masuk (plat_nomor, qr_token, waktu_masuk, status_keluar) 
                         VALUES (%s, %s, %s, %s)"""
        cursor.execute(insert_query, values)
        connection.commit()
        
        # Log activity
        details = f'Auto-detected and entered with QR: {qr_token}, confidence: {confidence:.2f}'
        if bbox:
            details += f', bbox: {bbox}'
        log_activity('AUTO_ENTRY', clean_plate, details)
        
        print(f"✅ Kendaraan {clean_plate} berhasil disimpan ke database dengan QR: {qr_token}")
        return True
        
    except Error as e:
        print(f"Error auto-saving detection: {e}")
        return False
    finally:
        cursor.close()
        connection.close()

# Inisialisasi device (GPU/CPU)
device = "cuda" if torch.cuda.is_available() else "cpu"
print(f"Menggunakan device: {device.upper()}")

def load_models():
    global yolo_model, ocr_model, processor

    try:
        print("Memuat model YOLO...")
        # Coba berbagai path untuk model YOLO
        yolo_paths = [
            "E:/Projek ML/Projek ML/models/best.pt",
            "models/best.pt",
            "/models/best.pt",
            "./models/best.pt",
            "E:/Projek ML/Projek ML/models/best.pt",
            "C:/Users/Nabila Mumtaz/OneDrive/Documents/Machine Learning/best.pt",
            "best.pt",
            "./best.pt"
        ]
        
        yolo_loaded = False
        for path in yolo_paths:
            if os.path.exists(path):
                try:
                    yolo_model = YOLO(path)
                    yolo_model.to(device)
                    print(f"Model YOLO berhasil dimuat dari: {path}")
                    yolo_loaded = True
                    break
                except Exception as e:
                    print(f"Gagal memuat YOLO dari {path}: {e}")
                    continue
        
        if not yolo_loaded:
            print("PERINGATAN: Model YOLO tidak ditemukan! Menggunakan YOLOv8n sebagai fallback...")
            yolo_model = YOLO('yolov8n.pt')
            yolo_model.to(device)
            print("Model YOLOv8n berhasil dimuat sebagai fallback")
    
    except Exception as e:
        print(f"Error loading YOLO model: {e}")
        yolo_model = None
    
    try:
        print("Memuat model OCR...")
        # Coba berbagai path untuk model TrOCR
        ocr_paths = [
            "E:/Projek ML/Projek ML/models/trocr_local",
            "models/trocr_local",
            "/models/trocr_local",
            "./models/trocr_local",
            "E:/Projek ML/Projek ML/models/trocr_local",
            "trocr_local",
            "./trocr_local", 
            "microsoft/trocr-base-printed"
        ]
        
        ocr_loaded = False
        for path in ocr_paths:
            try:
                if path.startswith("microsoft/"):
                    print(f"Mengunduh model TrOCR dari Hugging Face: {path}")
                else:
                    print(f"Mencoba memuat TrOCR dari: {path}")
                    
                ocr_model = VisionEncoderDecoderModel.from_pretrained(path).to(device)
                processor = TrOCRProcessor.from_pretrained(path)
                print(f"Model TrOCR berhasil dimuat dari: {path}")
                ocr_loaded = True
                break
            except Exception as e:
                print(f"Gagal memuat TrOCR dari {path}: {e}")
                continue
        
        if not ocr_loaded:
            print("PERINGATAN: Tidak dapat memuat model TrOCR!")
            ocr_model = None
            processor = None
    
    except Exception as e:
        print(f"Error loading OCR model: {e}")
        ocr_model = None
        processor = None
    
    # Status model
    if yolo_model and ocr_model and processor:
        print("✅ Semua model berhasil dimuat!")
        return True
    elif yolo_model:
        print("⚠️ Hanya model YOLO yang berhasil dimuat")
        return True
    else:
        print("❌ Gagal memuat model!")
        return False

# Load models saat startup
print("Memulai pemuatan model...")
models_loaded = load_models()

# ========== CAMERA MANAGEMENT ==========
def get_camera():
    global camera
    with camera_lock:
        if camera is None or not camera.isOpened():
            temp_cap = cv2.VideoCapture(0)
            if temp_cap.isOpened():
                ret, frame = temp_cap.read()
                if ret:
                    camera = temp_cap
                else:
                    temp_cap.release()
        return camera

def release_camera():
    global camera
    with camera_lock:
        if camera is not None:
            camera.release()
            camera = None

# ========== DATABASE ENDPOINTS ==========
@app.route("/api/vehicles", methods=['GET'])
def get_all_vehicles():
    """Get all vehicles currently in parking"""
    connection = get_db_connection()
    if not connection:
        return jsonify({'error': 'Database connection failed'}), 500
    
    try:
        cursor = connection.cursor(dictionary=True)
        query = """SELECT id, plat_nomor, qr_token, waktu_masuk, waktu_keluar, status_keluar 
                  FROM kendaraan_masuk 
                  ORDER BY waktu_masuk DESC"""
        cursor.execute(query)
        vehicles = cursor.fetchall()
        
        # Convert datetime to string for JSON serialization
        for vehicle in vehicles:
            if vehicle['waktu_masuk']:
                vehicle['waktu_masuk'] = vehicle['waktu_masuk'].strftime('%Y-%m-%d %H:%M:%S')
            if vehicle['waktu_keluar']:
                vehicle['waktu_keluar'] = vehicle['waktu_keluar'].strftime('%Y-%m-%d %H:%M:%S')
        
        return jsonify({'vehicles': vehicles})
    except Error as e:
        return jsonify({'error': f'Database error: {e}'}), 500
    finally:
        cursor.close()
        connection.close()

@app.route("/api/vehicles/active", methods=['GET'])
def get_active_vehicles():
    """Get vehicles currently in parking (not yet exited)"""
    connection = get_db_connection()
    if not connection:
        return jsonify({'error': 'Database connection failed'}), 500
    
    try:
        cursor = connection.cursor(dictionary=True)
        query = """SELECT id, plat_nomor, qr_token, waktu_masuk 
                  FROM kendaraan_masuk 
                  WHERE status_keluar = 0 
                  ORDER BY waktu_masuk DESC"""
        cursor.execute(query)
        vehicles = cursor.fetchall()
        
        # Convert datetime to string
        for vehicle in vehicles:
            if vehicle['waktu_masuk']:
                vehicle['waktu_masuk'] = vehicle['waktu_masuk'].strftime('%Y-%m-%d %H:%M:%S')
        
        return jsonify({'vehicles': vehicles, 'count': len(vehicles)})
    except Error as e:
        return jsonify({'error': f'Database error: {e}'}), 500
    finally:
        cursor.close()
        connection.close()

@app.route("/api/vehicle/entry", methods=['POST'])
def vehicle_entry():
    """Register vehicle entry to parking"""
    data = request.get_json()
    plat_nomor = data.get('plat_nomor')
    
    if not plat_nomor:
        return jsonify({'error': 'Plat nomor required'}), 400
    
    connection = get_db_connection()
    if not connection:
        return jsonify({'error': 'Database connection failed'}), 500
    
    try:
        cursor = connection.cursor()
        
        # Check if vehicle is already inside
        check_query = """SELECT id FROM kendaraan_masuk 
                        WHERE plat_nomor = %s AND status_keluar = 0"""
        cursor.execute(check_query, (plat_nomor,))
        existing = cursor.fetchone()
        
        if existing:
            return jsonify({'error': 'Kendaraan sudah berada di dalam parkir'}), 400
        
        # Generate QR token
        qr_token = create_qr_token()
        waktu_masuk = datetime.now()
        
        # Insert new entry
        insert_query = """INSERT INTO kendaraan_masuk (plat_nomor, qr_token, waktu_masuk, status_keluar) 
                         VALUES (%s, %s, %s, %s)"""
        values = (plat_nomor, qr_token, waktu_masuk, 0)
        cursor.execute(insert_query, values)
        connection.commit()

        # Send QR code via Telegram
        user_query = "SELECT nama, chat_id FROM data_pengguna WHERE plat_nomor = %s"
        cursor.execute(user_query, (plat_nomor,))
        user_data = cursor.fetchone()
        
        if user_data and user_data[1]:
            send_qr(qr_token, user_data[0], user_data[1], waktu_masuk.strftime('%Y-%m-%d %H:%M:%S'))
            print(f"QR code sent to {user_data[0]} via Telegram")
        else:
            print(f"Akun Telegram untuk plat {plat_nomor} tidak ditemukan di database.")
        
        # Log activity
        log_activity('ENTRY', plat_nomor, f'Vehicle entered with QR: {qr_token}')
        
        # Generate QR Code for response
        qr_data = {
            'plat_nomor': plat_nomor,
            'qr_token': qr_token,
            'waktu_masuk': waktu_masuk.strftime('%Y-%m-%d %H:%M:%S')
        }
        
        qr = qrcode.QRCode(version=1, box_size=10, border=5)
        qr.add_data(str(qr_data))
        qr.make(fit=True)
        
        qr_img = qr.make_image(fill_color="black", back_color="white")
        buffer = BytesIO()
        qr_img.save(buffer, format='PNG')
        qr_base64 = base64.b64encode(buffer.getvalue()).decode()
        
        return jsonify({
            'success': True,
            'message': 'Kendaraan berhasil masuk parkir',
            'data': {
                'plat_nomor': plat_nomor,
                'qr_token': qr_token,
                'waktu_masuk': waktu_masuk.strftime('%Y-%m-%d %H:%M:%S'),
                'qr_code': f'data:image/png;base64,{qr_base64}'
            }
        })
        
    except Error as e:
        return jsonify({'error': f'Database error: {e}'}), 500
    finally:
        cursor.close()
        connection.close()

@app.route("/api/vehicle/exit", methods=['POST'])
def vehicle_exit():
    """Process vehicle exit dari parking dengan validasi"""
    data = request.get_json()
    qr_token = data.get('qr_token')
    
    if not qr_token:
        return jsonify({'error': 'QR token diperlukan'}), 400
    
    connection = get_db_connection()
    if not connection:
        return jsonify({'error': 'Koneksi database gagal'}), 500
    
    try:
        cursor = connection.cursor(dictionary=True)
        
        # Cari kendaraan berdasarkan QR token yang masih aktif
        find_query = """SELECT 
                        km.id, 
                        km.plat_nomor, 
                        km.qr_token, 
                        km.waktu_masuk, 
                        km.status_keluar,
                        dp.nama as pemilik
                       FROM kendaraan_masuk km
                       LEFT JOIN data_pengguna dp ON km.plat_nomor = dp.plat_nomor 
                       WHERE km.qr_token = %s AND km.status_keluar = 0"""
        
        cursor.execute(find_query, (qr_token,))
        vehicle = cursor.fetchone()
        
        if not vehicle:
            return jsonify({
                'error': 'QR token tidak valid atau kendaraan sudah keluar dari parkir'
            }), 404
        
        # Update waktu keluar dan status
        waktu_keluar = datetime.now()
        update_query = """UPDATE kendaraan_masuk 
                         SET waktu_keluar = %s, status_keluar = 1 
                         WHERE id = %s"""
        cursor.execute(update_query, (waktu_keluar, vehicle['id']))
        connection.commit()
        
        # Hitung durasi parkir
        waktu_masuk = vehicle['waktu_masuk']
        durasi = waktu_keluar - waktu_masuk
        jam = durasi.seconds // 3600
        menit = (durasi.seconds % 3600) // 60
        durasi_str = f"{durasi.days * 24 + jam} jam {menit} menit"
        
        # Log aktivitas keluar
        log_activity('EXIT', vehicle['plat_nomor'], 
                    f'Kendaraan keluar dengan QR: {qr_token}, durasi: {durasi_str}')
        
        return jsonify({
            'success': True,
            'message': 'Kendaraan berhasil keluar dari parkir',
            'data': {
                'plat_nomor': vehicle['plat_nomor'],
                'pemilik': vehicle['pemilik'] or 'Tidak terdaftar',
                'qr_token': vehicle['qr_token'],
                'waktu_masuk': waktu_masuk.strftime('%d/%m/%Y %H:%M:%S'),
                'waktu_keluar': waktu_keluar.strftime('%d/%m/%Y %H:%M:%S'),
                'durasi_parkir': durasi_str
            }
        })
        
    except Error as e:
        return jsonify({'error': f'Database error: {e}'}), 500
    finally:
        cursor.close()
        connection.close()


@app.route("/api/logs", methods=['GET'])
def get_system_logs():
    """Get system activity logs"""
    connection = get_db_connection()
    if not connection:
        return jsonify({'error': 'Database connection failed'}), 500
    
    try:
        cursor = connection.cursor(dictionary=True)
        
        # Get limit from query parameter
        limit = request.args.get('limit', 50, type=int)
        
        query = """SELECT id, activity_type, plat_nomor, details, timestamp 
                  FROM system_logs 
                  ORDER BY timestamp DESC 
                  LIMIT %s"""
        cursor.execute(query, (limit,))
        logs = cursor.fetchall()
        
        # Convert datetime to string
        for log in logs:
            if log['timestamp']:
                log['timestamp'] = log['timestamp'].strftime('%Y-%m-%d %H:%M:%S')
        
        return jsonify({'logs': logs})
    except Error as e:
        return jsonify({'error': f'Database error: {e}'}), 500
    finally:
        cursor.close()
        connection.close()

@app.route("/api/vehicle/info", methods=["GET"])
def get_vehicle_by_qr():
    """Ambil informasi kendaraan berdasarkan QR token"""
    qr_token = request.args.get("qr_token")
    if not qr_token:
        return jsonify({"error": "QR token is required"}), 400

    connection = get_db_connection()
    if not connection:
        return jsonify({"error": "Database connection failed"}), 500

    try:
        cursor = connection.cursor(dictionary=True)
        
        # Query lengkap dengan informasi kendaraan
        query = """SELECT 
                    km.id,
                    km.plat_nomor, 
                    km.qr_token,
                    km.waktu_masuk, 
                    km.waktu_keluar,
                    km.status_keluar,
                    dp.nama as pemilik,
                    dp.chat_id,
                    CASE 
                        WHEN km.status_keluar = 0 THEN 'AKTIF'
                        ELSE 'KELUAR'
                    END as status
                   FROM kendaraan_masuk km
                   LEFT JOIN data_pengguna dp ON km.plat_nomor = dp.plat_nomor
                   WHERE km.qr_token = %s"""
        
        cursor.execute(query, (qr_token,))
        vehicle = cursor.fetchone()

        if not vehicle:
            return jsonify({"error": "QR token tidak ditemukan dalam sistem"}), 404

        # Format waktu untuk display yang lebih baik
        if vehicle['waktu_masuk']:
            vehicle['waktu_masuk'] = vehicle['waktu_masuk'].strftime('%d/%m/%Y %H:%M:%S')
        
        if vehicle['waktu_keluar']:
            vehicle['waktu_keluar'] = vehicle['waktu_keluar'].strftime('%d/%m/%Y %H:%M:%S')
        else:
            vehicle['waktu_keluar'] = None

        # Hitung durasi parkir jika masih aktif
        if vehicle['status_keluar'] == 0:
            from datetime import datetime
            waktu_masuk_obj = datetime.strptime(vehicle['waktu_masuk'], '%d/%m/%Y %H:%M:%S')
            durasi = datetime.now() - waktu_masuk_obj
            jam = durasi.seconds // 3600
            menit = (durasi.seconds % 3600) // 60
            vehicle['durasi_parkir'] = f"{durasi.days * 24 + jam} jam {menit} menit"
        else:
            vehicle['durasi_parkir'] = "Sudah keluar"

        return jsonify({
            "success": True,
            "vehicle": vehicle
        })
    
    except Error as e:
        return jsonify({"error": f"Database error: {str(e)}"}), 500
    finally:
        cursor.close()
        connection.close()

@app.route("/api/vehicle_info/<plat_nomor>")
def get_vehicle_info(plat_nomor):
    conn = get_db_connection()
    if not conn:
        return jsonify({"error": "Database connection failed"}), 500

    try:
        cursor = conn.cursor(dictionary=True)
        # Ambil semua data kendaraan tanpa dibatasi status_keluar
        cursor.execute("""
            SELECT * FROM kendaraan_masuk
            WHERE plat_nomor = %s
            ORDER BY waktu_masuk ASC
        """, (plat_nomor.upper(),))
        records = cursor.fetchall()

        if not records:
            return jsonify({"found": False, "message": f"Plat {plat_nomor.upper()} tidak ditemukan di sistem."}), 404

        # Statistik dasar
        total_visits = len(records)
        total_exits = sum(1 for r in records if r['status_keluar'] == 1)
        
        # Waktu masuk dan keluar
        entry_times = [r['waktu_masuk'] for r in records if r['waktu_masuk']]
        exit_times = [r['waktu_keluar'] for r in records if r['waktu_keluar']]

        # Hitung durasi parkir (dalam menit)
        durations = []
        for r in records:
            if r['waktu_masuk'] and r['waktu_keluar']:
                duration_seconds = (r['waktu_keluar'] - r['waktu_masuk']).total_seconds()
                durations.append(int(duration_seconds / 60))  # Convert to minutes
        
        # Statistik durasi
        avg_duration = int(sum(durations) / len(durations)) if durations else 0
        longest_stay = max(durations) if durations else 0
        shortest_stay = min(durations) if durations else 0
        total_parking_minutes = sum(durations)

        # Pola waktu masuk (jam favorit)
        entry_hours = [r['waktu_masuk'].hour for r in records if r['waktu_masuk']]
        favorite_hour = Counter(entry_hours).most_common(1)
        favorite_entry_hour = favorite_hour[0][0] if favorite_hour else "-"

        # Hari favorit (nama hari dalam bahasa Indonesia)
        day_names = {
            'Monday': 'Senin',
            'Tuesday': 'Selasa', 
            'Wednesday': 'Rabu',
            'Thursday': 'Kamis',
            'Friday': 'Jumat',
            'Saturday': 'Sabtu',
            'Sunday': 'Minggu'
        }
        entry_days = [day_names[r['waktu_masuk'].strftime('%A')] for r in records if r['waktu_masuk']]
        favorite_day_count = Counter(entry_days).most_common(1)
        favorite_day = favorite_day_count[0][0] if favorite_day_count else "-"

        # Kunjungan hari ini
        today_str = datetime.now().strftime('%Y-%m-%d')
        today_visits = sum(1 for r in records if r['waktu_masuk'] and r['waktu_masuk'].strftime('%Y-%m-%d') == today_str)

        # Kunjungan bulan ini
        month_str = datetime.now().strftime('%Y-%m')
        this_month_visits = sum(1 for r in records if r['waktu_masuk'] and r['waktu_masuk'].strftime('%Y-%m') == month_str)

        # Completion rate (persentase kendaraan yang sudah keluar)
        completion_rate = round((total_exits / total_visits) * 100, 1) if total_visits > 0 else 0

        # Status sekarang (apakah sedang parkir atau tidak)
        current_record = [r for r in records if r['status_keluar'] == 0]
        current_status = "masuk" if current_record else "keluar"
        current_entry_time = current_record[-1]['waktu_masuk'].strftime('%Y-%m-%d %H:%M:%S') if current_record else None

        # Pola kunjungan berdasarkan frekuensi
        if total_visits >= 20:
            visit_pattern = "Sangat Reguler"
        elif total_visits >= 10:
            visit_pattern = "Reguler"
        elif total_visits >= 5:
            visit_pattern = "Cukup Sering"
        else:
            visit_pattern = "Sporadis"

        # Rata-rata frekuensi kunjungan (berapa hari sekali)
        if this_month_visits > 0:
            days_in_month = 30
            avg_frequency = round(days_in_month / this_month_visits, 1)
        else:
            avg_frequency = "-"

        # Format history untuk tampilan tabel
        history = []
        for r in records:
            history.append({
                "waktu_masuk": r['waktu_masuk'].strftime('%Y-%m-%d %H:%M:%S') if r['waktu_masuk'] else None,
                "waktu_keluar": r['waktu_keluar'].strftime('%Y-%m-%d %H:%M:%S') if r['waktu_keluar'] else None,
                "status": "masuk" if r['status_keluar'] == 0 else "keluar"
            })

        # Reverse history agar yang terbaru di atas
        history.reverse()

        return jsonify({
            "found": True,
            "plat_nomor": plat_nomor.upper(),
            "current_status": current_status,
            "current_entry_time": current_entry_time,
            "total_visits": total_visits,
            "total_exits": total_exits,
            "avg_duration_minutes": avg_duration,
            "longest_stay_minutes": longest_stay,
            "shortest_stay_minutes": shortest_stay,
            "first_entry": entry_times[0].strftime('%Y-%m-%d %H:%M:%S') if entry_times else "-",
            "last_entry": entry_times[-1].strftime('%Y-%m-%d %H:%M:%S') if entry_times else "-",
            "today_visits": today_visits,
            "total_parking_minutes": total_parking_minutes,
            "this_month_visits": this_month_visits,
            "completion_rate": completion_rate,
            "favorite_entry_hour": favorite_entry_hour,
            "favorite_day": favorite_day,
            "visit_pattern": visit_pattern,
            "avg_frequency": avg_frequency,
            "history": history
        })

    except Exception as e:
        print(f"Error in get_vehicle_info: {str(e)}")  # Debug log
        return jsonify({"error": f"Database error: {str(e)}"}), 500
    finally:
        if cursor:
            cursor.close()
        if conn:
            conn.close()

@app.route('/api/activity_trend')
def activity_trend():
    conn = get_db_connection()
    cursor = conn.cursor()

    today = datetime.now()
    labels = []
    masuk = []
    keluar = []
    for i in range(7):
        day = today - timedelta(days=6-i)
        label = day.strftime('%A')  # e.g. Senin
        date_str = day.strftime('%Y-%m-%d')

        # Kendaraan Masuk hari itu
        cursor.execute("SELECT COUNT(*) FROM kendaraan_masuk WHERE DATE(waktu_masuk)=%s", (date_str,))
        masuk.append(cursor.fetchone()[0])

        # Kendaraan Keluar hari itu
        cursor.execute("SELECT COUNT(*) FROM kendaraan_masuk WHERE DATE(waktu_keluar)=%s AND status_keluar=1", (date_str,))
        keluar.append(cursor.fetchone()[0])

        labels.append(label)

    cursor.close()
    conn.close()
    return jsonify({'labels': labels, 'masuk': masuk, 'keluar': keluar})

@app.route('/api/parking/stats')
def parking_stats():
    conn = get_db_connection()
    cursor = conn.cursor()

    # Total kendaraan aktif (belum keluar)
    cursor.execute("SELECT COUNT(*) FROM kendaraan_masuk WHERE status_keluar=0")
    kendaraan_aktif = cursor.fetchone()[0]

    # Total kendaraan (semua entri unik, atau semua baris)
    cursor.execute("SELECT COUNT(*) FROM kendaraan_masuk")
    total_kendaraan = cursor.fetchone()[0]

    cursor.close()
    conn.close()
    return jsonify({'stats': {'kendaraan_aktif': kendaraan_aktif, 'total_kendaraan': total_kendaraan}})


# ========== ROUTE STATUS MODEL ==========
@app.route("/model_status")
def model_status():
    """Endpoint untuk mengecek status model"""
    status = {
        'yolo_loaded': yolo_model is not None,
        'ocr_loaded': ocr_model is not None and processor is not None,
        'all_loaded': yolo_model is not None and ocr_model is not None and processor is not None,
        'database_connected': get_db_connection() is not None
    }
    return jsonify(status)

@app.route("/reload_models")
def reload_models():
    """Endpoint untuk memuat ulang model"""
    global models_loaded
    print("Memuat ulang model...")
    models_loaded = load_models()
    return jsonify({'success': models_loaded, 'message': 'Model reload completed'})

# ========== ROUTE TEMPLATE ==========
@app.route("/")
def index():
    return render_template("index.html")

@app.route("/services")
def services():
    return render_template("services.html")

@app.route("/courses")
def courses():
    return render_template("courses.html")

@app.route("/about")
def about():
    return render_template("about.html")

@app.route("/team")
def team():
    return render_template("team.html")

@app.route("/events")
def events():
    return render_template("events.html")

@app.route("/contact")
def contact():
    return render_template("contact.html")

@app.route("/dashboard")
def dashboard():
    return render_template("dashboard.html")

@app.route("/entry")
def entry():
    return render_template("entry.html")

@app.route("/exit")
def exit_page():
    return render_template("exit.html")

# ========== STREAM KAMERA ==========
@app.route("/video_feed")
def video_feed():
    return Response(gen_frames(), mimetype='multipart/x-mixed-replace; boundary=frame')

def gen_frames():
    try:
        while True:
            cap = get_camera()
            if cap is None:
                # Kirim frame kosong jika kamera tidak tersedia
                dummy_frame = np.zeros((480, 640, 3), dtype=np.uint8)
                cv2.putText(dummy_frame, 'Camera Not Available', (200, 240), 
                           cv2.FONT_HERSHEY_SIMPLEX, 1, (255, 255, 255), 2)
                ret, buffer = cv2.imencode('.jpg', dummy_frame)
                frame = buffer.tobytes()
                yield (b'--frame\r\n'
                       b'Content-Type: image/jpeg\r\n\r\n' + frame + b'\r\n')
                time.sleep(0.1)
                continue
                
            success, frame = cap.read()
            if not success:
                # Reset kamera jika gagal membaca
                release_camera()
                time.sleep(0.1)
                continue
            else:
                # Resize frame untuk performa lebih baik
                frame = cv2.resize(frame, (640, 480))
                ret, buffer = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
                frame_bytes = buffer.tobytes()
                yield (b'--frame\r\n'
                       b'Content-Type: image/jpeg\r\n\r\n' + frame_bytes + b'\r\n')
    finally:
        release_camera()

# ========== CAPTURE FRAME FOR DETECTION ==========
@app.route('/capture_frame', methods=['GET'])
def capture_frame():
    """Endpoint untuk mengambil frame saat ini dari kamera"""
    try:
        cap = get_camera()
        if cap is None:
            return jsonify({'error': 'Kamera tidak tersedia'}), 500
            
        success, frame = cap.read()
        if not success:
            return jsonify({'error': 'Gagal mengambil frame dari kamera'}), 500
            
        # Encode frame ke base64
        frame = cv2.resize(frame, (640, 480))
        ret, buffer = cv2.imencode('.jpg', frame)
        if not ret:
            return jsonify({'error': 'Gagal encode frame'}), 500
            
        image_base64 = base64.b64encode(buffer).decode('utf-8')
        return jsonify({'image': f'data:image/jpeg;base64,{image_base64}'})
        
    except Exception as e:
        print(f"Error in capture_frame: {e}")
        return jsonify({'error': 'Gagal mengambil frame'}), 500

# ========== DETEKSI PLAT NOMOR DENGAN AUTO SAVE ==========
@app.route('/detect_plate', methods=['POST'])
def detect_plate():
    """Deteksi plat nomor dengan optimasi performa dan auto save"""
    try:
        # Cek apakah model sudah dimuat
        if yolo_model is None:
            return jsonify({'error': 'Model YOLO belum dimuat dengan benar. Silakan restart aplikasi atau periksa path model.'}), 500
            
        data = request.get_json()
        if not data or 'image' not in data:
            return jsonify({'error': 'Data gambar tidak ditemukan'}), 400
            
        # Decode base64 image
        try:
            image_data = data['image'].split(',')[1]
            image_bytes = base64.b64decode(image_data)
            nparr = np.frombuffer(image_bytes, np.uint8)
            frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
            
            if frame is None:
                return jsonify({'error': 'Gagal decode gambar'}), 400
                
        except Exception as e:
            print(f"Error decoding image: {e}")
            return jsonify({'error': 'Format gambar tidak valid'}), 400

        # Deteksi dengan YOLO - Langsung menggunakan frame tanpa menyimpan file
        try:
            with torch.no_grad():  # Optimasi memory
                results = yolo_model(frame)
                boxes = results[0].boxes
                
                if boxes is None or len(boxes) == 0:
                    return jsonify({'plate': 'Plat tidak terdeteksi', 'confidence': 0})

                # Ambil bbox dengan confidence tertinggi
                best_box = None
                best_conf = 0
                
                for box in boxes:
                    conf = float(box.conf[0])
                    if conf > best_conf:
                        best_conf = conf
                        best_box = box
                        
                if best_box is None or best_conf < 0.3:
                    return jsonify({'plate': f'Plat terdeteksi tapi confidence rendah ({best_conf:.2f})', 'confidence': best_conf})

                # Ambil koordinat bbox
                x1, y1, x2, y2 = best_box.xyxy[0].cpu().numpy().astype(int)
            
            # Pastikan koordinat dalam batas gambar
            h, w = frame.shape[:2]
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(w, x2), min(h, y2)
            
            # Crop area plat nomor
            plate_crop = frame[y1:y2, x1:x2]
            
            if plate_crop.size == 0:
                return jsonify({'plate': 'Area plat nomor kosong', 'confidence': best_conf})

        except Exception as e:
            print(f"Error in YOLO detection: {e}")
            return jsonify({'error': f'Gagal deteksi dengan YOLO: {str(e)}'}), 500

        # OCR dengan TrOCR (jika tersedia)
        result_text = "Teks tidak dapat dibaca"
        
        if ocr_model is not None and processor is not None:
            try:
                # Preprocessing gambar untuk OCR yang lebih baik
                plate_crop_resized = cv2.resize(plate_crop, (200, 50))
                
                # Enhance image untuk OCR
                gray = cv2.cvtColor(plate_crop_resized, cv2.COLOR_BGR2GRAY)
                enhanced = cv2.convertScaleAbs(gray, alpha=1.5, beta=30)
                
                # Konversi ke PIL
                pil_img = Image.fromarray(enhanced).convert('RGB')
                
                # OCR
                inputs = processor(images=pil_img, return_tensors="pt").to(device)
                generated_ids = ocr_model.generate(**inputs, max_length=20)
                result_text = processor.batch_decode(generated_ids, skip_special_tokens=True)[0]
                
                # Clean up hasil OCR
                result_text = result_text.strip()
                if not result_text:
                    result_text = "Teks tidak terbaca"
                    
            except Exception as e:
                print(f"Error in OCR: {e}")
                result_text = f"OCR Error: {str(e)}"
        else:
            result_text = "Model OCR tidak tersedia - hanya deteksi kotak plat"
            
        # Simpan crop hasil untuk debugging
        debug_path = f"debug_crop_{int(time.time())}.jpg"
        cv2.imwrite(debug_path, plate_crop)
        print(f"Debug: Crop disimpan di {debug_path}")

        # ========== AUTO SAVE KE DATABASE ==========
        bbox_info = [int(x1), int(y1), int(x2), int(y2)]
        auto_save_mode = data.get('auto_save', True)  # Default True untuk auto save
        saved_to_db = False
        
        if auto_save_mode and best_conf >= 0.5:  # Hanya save jika confidence >= 0.5
            saved_to_db = auto_save_detection(result_text, best_conf, bbox_info)

        # Cleanup file sementara
        try:
            if os.path.exists(temp_path):
                os.remove(temp_path)
        except:
            pass

        response_data = {
            'plate': result_text,
            'confidence': float(best_conf),
            'bbox': bbox_info,
            'debug_info': f'Detected box at ({x1},{y1})-({x2},{y2}) with confidence {best_conf:.3f}',
            'saved_to_database': saved_to_db
        }
        
        if saved_to_db:
            response_data['message'] = f'✅ Plat nomor "{result_text}" berhasil disimpan ke database!'
            
        elif auto_save_mode:
            response_data['message'] = f'⚠️ Plat nomor tidak disimpan (confidence terlalu rendah atau sudah ada di database)'
        
        return jsonify(response_data)

    except Exception as e:
        print(f"Error in detect_plate: {e}")
        return jsonify({'error': f'Gagal proses deteksi plat nomor: {str(e)}'}), 500

# ========== ENDPOINT DETEKSI DENGAN AUTO SAVE ON/OFF ==========
@app.route('/detect_plate_manual', methods=['POST'])
def detect_plate_manual():
    """Deteksi plat nomor tanpa auto save ke database"""
    data = request.get_json()
    data['auto_save'] = False  # Matikan auto save
    return detect_plate()

@app.route('/detect_and_save', methods=['POST'])
def detect_and_save():
    """Deteksi plat nomor dengan paksa save ke database"""
    data = request.get_json()
    data['auto_save'] = True  # Aktifkan auto save
    return detect_plate()

# ========== CLEANUP ON EXIT ==========
import atexit

def cleanup():
    release_camera()
    # Cleanup temp files
    if os.path.exists("temp.jpg"):
        try:
            os.remove("temp.jpg")
        except:
            pass

atexit.register(cleanup)

# ========== RUN APLIKASI ==========
if __name__ == "__main__":
    try:
        app.run(host='127.0.0.1', port=5000, debug=True, threaded=True)
    except KeyboardInterrupt:
        print("Aplikasi dihentikan...")
    finally:
        cleanup()