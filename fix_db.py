import sqlite3
import glob

# Quét tìm tất cả các file có đuôi .db hoặc .sqlite trong thư mục gốc và thư mục instance
db_files = glob.glob("*.db") + glob.glob("instance/*.db") + glob.glob("*.sqlite") + glob.glob("instance/*.sqlite")

found = False
for db_path in db_files:
    try:
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        # Kiểm tra xem file này có bảng 'setting' không
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='setting';")
        if cursor.fetchone():
            print(f"🎯 ĐÃ TÌM THẤY file Database chính xác tại: {db_path}")
            found = True
            try:
                conn.execute("ALTER TABLE setting ADD COLUMN scam_spike_percent_tier2 FLOAT DEFAULT 1000.0;")
                conn.commit()
                print("✅ Đã chèn thành công cột 'scam_spike_percent_tier2'!")
            except Exception as ex:
                print(f"⚠️ Cột này có thể đã được thêm từ trước: {ex}")
        conn.close()
    except Exception:
        pass

if not found:
    print("❌ Không tìm thấy file database nào có chứa bảng 'setting'. Bạn đang dùng file DB tên là gì vậy?")