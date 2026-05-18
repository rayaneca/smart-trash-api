import os
import uuid
from datetime import datetime, timedelta
from flask import Flask, request, jsonify
from flask_cors import CORS
from pymongo import MongoClient
from dotenv import load_dotenv
import json

# تحميل المتغيرات من ملف .env
load_dotenv()

# إنشاء تطبيق Flask
app = Flask(__name__)
CORS(app)  # هذا يحل مشكلة CORS للتطبيقات المختلفة

# الاتصال بـ MongoDB Atlas (من .env)
mongodb_uri = os.getenv("MONGODB_URI")
client = MongoClient(mongodb_uri)
db = client['smart_trash_db']  # اسم قاعدة البيانات

# تعريف المجموعات (Collections)
users_collection = db['users']
qr_sessions_collection = db['qr_sessions']
transactions_collection = db['transactions']

print("✅ API Server is running...")
print(f"📁 Database: {db.name}")

# ------------------- مسارات API -------------------

@app.route('/', methods=['GET'])
def home():
    """صفحة رئيسية للتحقق من أن الـ API يعمل"""
    return jsonify({
        "status": "online",
        "message": "Smart Trash API is working!",
        "endpoints": {
            "/create-user": "POST - Create a new user",
            "/generate-qr": "POST - Generate QR code for trash bin",
            "/scan-qr": "POST - User scans QR code",
            "/esp-confirm": "POST - ESP32 confirms trash disposal",
            "/user/<user_id>/points": "GET - Get user points"
        }
    })


@app.route('/create-user', methods=['POST'])
def create_user():
    """إنشاء مستخدم جديد"""
    try:
        data = request.json
        username = data.get('username')
        
        if not username:
            return jsonify({"error": "Username is required"}), 400
        
        # التحقق من أن المستخدم غير موجود مسبقاً
        existing_user = users_collection.find_one({"username": username})
        if existing_user:
            return jsonify({"error": "Username already exists"}), 400
        
        # إنشاء مستخدم جديد
        user = {
            "username": username,
            "points": 0,
            "created_at": datetime.now()
        }
        
        result = users_collection.insert_one(user)
        
        return jsonify({
            "success": True,
            "user_id": str(result.inserted_id),
            "username": username,
            "points": 0
        }), 201
        
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/generate-qr', methods=['POST'])
def generate_qr():
    """إنشاء QR code جديد للحاوية (للاستخدام من قبل الـ Admin أو التطبيق)"""
    try:
        data = request.json
        qr_code_id = data.get('qr_code_id', f"TRASH_{uuid.uuid4().hex[:8]}")
        points = data.get('points', 10)
        
        # إنشاء Session ID فريد
        session_id = str(uuid.uuid4())
        
        # حفظ الجلسة في قاعدة البيانات
        session = {
            "qr_code_id": qr_code_id,
            "session_id": session_id,
            "user_id": None,  # سيتم تعيينه عند مسح QR
            "status": "pending",  # pending, completed, expired
            "points": points,
            "created_at": datetime.now(),
            "expires_at": datetime.now() + timedelta(minutes=5)  # تنتهي بعد 5 دقائق
        }
        
        qr_sessions_collection.insert_one(session)
        
        # البيانات التي سيتم تشفيرها في QR code
        qr_data = json.dumps({
            "qr_code_id": qr_code_id,
            "session_id": session_id
        })
        
        return jsonify({
            "success": True,
            "qr_data": qr_data,  # هذا النص سيتم تحويله إلى QR code في التطبيق
            "session_id": session_id,
            "points": points
        }), 201
        
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/scan-qr', methods=['POST'])
def scan_qr():
    """المستخدم يمسح QR code - يربط الجلسة بالمستخدم"""
    try:
        data = request.json
        user_id = data.get('user_id')
        qr_data_string = data.get('qr_data')
        
        if not user_id or not qr_data_string:
            return jsonify({"error": "user_id and qr_data are required"}), 400
        
        # فك تشفير بيانات QR
        qr_info = json.loads(qr_data_string)
        session_id = qr_info.get('session_id')
        
        # البحث عن الجلسة
        session = qr_sessions_collection.find_one({
            "session_id": session_id,
            "status": "pending",
            "expires_at": {"$gt": datetime.now()}
        })
        
        if not session:
            return jsonify({
                "success": False,
                "message": "QR code غير صالح أو منتهي الصلاحية"
            }), 404
        
        # ربط الجلسة بالمستخدم
        qr_sessions_collection.update_one(
            {"_id": session["_id"]},
            {"$set": {"user_id": user_id}}
        )
        
        return jsonify({
            "success": True,
            "session_id": session_id,
            "points": session["points"],
            "message": "الرجاء وضع النفايات في الحاوية"
        }), 200
        
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/esp-confirm', methods=['POST'])
def esp_confirm():
    """ESP32 يرسل تأكيداً بعد رمي النفايات"""
    try:
        data = request.json
        session_id = data.get('session_id')
        esp32_id = data.get('esp32_id', 'unknown')
        
        if not session_id:
            return jsonify({"error": "session_id is required"}), 400
        
        # البحث عن الجلسة
        session = qr_sessions_collection.find_one({
            "session_id": session_id,
            "status": "pending"
        })
        
        if not session:
            return jsonify({
                "success": False,
                "message": "جلسة غير صالحة"
            }), 404
        
        # تحديث حالة الجلسة
        qr_sessions_collection.update_one(
            {"_id": session["_id"]},
            {"$set": {"status": "completed", "esp32_id": esp32_id}}
        )
        
        # إضافة النقاط للمستخدم
        if session.get("user_id"):
            # زيادة النقاط للمستخدم
            users_collection.update_one(
                {"_id": session["user_id"]},
                {"$inc": {"points": session["points"]}}
            )
            
            # الحصول على الرصيد الجديد
            user = users_collection.find_one({"_id": session["user_id"]})
            
            # تسجيل المعاملة
            transaction = {
                "user_id": session["user_id"],
                "points": session["points"],
                "type": "trash_disposal",
                "qr_code_id": session["qr_code_id"],
                "timestamp": datetime.now()
            }
            transactions_collection.insert_one(transaction)
            
            new_points = user["points"] if user else session["points"]
        else:
            new_points = 0
        
        return jsonify({
            "success": True,
            "message": "تم تأكيد رمي النفايات",
            "points_awarded": session["points"],
            "user_new_points": new_points
        }), 200
        
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route('/user/<user_id>/points', methods=['GET'])
def get_user_points(user_id):
    """الحصول على رصيد المستخدم"""
    try:
        user = users_collection.find_one({"_id": user_id})
        
        if not user:
            return jsonify({"error": "User not found"}), 404
        
        # تحويل ObjectId إلى string ليكون متوافقاً مع JSON
        user["_id"] = str(user["_id"])
        user["created_at"] = str(user["created_at"])
        
        return jsonify({
            "success": True,
            "user": user
        }), 200
        
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# تشغيل الخادم
if __name__ == '__main__':
    port = int(os.getenv('PORT', 5000))
    app.run(host='0.0.0.0', port=port, debug=True)