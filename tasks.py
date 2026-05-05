import time, json, threading, requests
from flask import current_app
from sqlalchemy import text
from extensions import db, scheduler
import services
from p2p_core import fetch_and_calculate_for_group, process_and_track_pairs

app_instance = None
db_initialized = False

def accounts_job_task():
    global app_instance
    if not app_instance: return
    try:
        with app_instance.app_context():
            groups = services.get_sheet_names()
            curr_time = time.time()
            for g in groups:
                accs = services.get_accounts_by_sheet(g)
                data_str = json.dumps(accs)
                for _ in range(5):
                    try:
                        with db.engine.connect() as conn:
                            exists = conn.execute(text("SELECT 1 FROM accounts_cache WHERE group_name=:g"), {"g": g}).scalar()
                            if exists: conn.execute(text("UPDATE accounts_cache SET accounts_data=:d, updated_at=:u WHERE group_name=:g"), {"g": g, "d": data_str, "u": curr_time})
                            else: conn.execute(text("INSERT INTO accounts_cache (group_name, accounts_data, updated_at) VALUES (:g, :d, :u)"), {"g": g, "d": data_str, "u": curr_time})
                            conn.commit()
                        break
                    except Exception as e:
                        if 'locked' in str(e).lower(): time.sleep(1)
                        else: break
            
            try:
                url_uids = "https://script.google.com/macros/s/AKfycbxEGL7rgE4cN0KWaUoCmY9lqN13Iy_Bh1ScWqv9BjnFwayp8FJkl3kJqnNAX4LWY7WYSA/exec?sheet=hr-2fa"
                res_uids = requests.get(url_uids, timeout=15).json()
                internal_uids = set()
                if res_uids.get('status') != 'error':
                    for row in res_uids.get('data', []):
                        for key, val in row.items():
                            if val:
                                internal_uids.add(str(val).strip())
                
                if internal_uids:
                    for _ in range(5):
                        try:
                            with db.engine.connect() as conn:
                                conn.execute(text("INSERT OR REPLACE INTO internal_uids_cache (id, uids_data, updated_at) VALUES (1, :d, :u)"), {"d": json.dumps(list(internal_uids)), "u": curr_time})
                                conn.commit()
                            break
                        except Exception as e:
                            if 'locked' in str(e).lower(): time.sleep(1)
                            else: break
            except Exception as e:
                print("Lỗi fetch UID nội bộ từ hr-2fa:", e)

            db.session.remove()
    except Exception as e:
        print(f"Lỗi chạy Cronjob Accounts: {e}")

def pending_job_task():
    global app_instance
    if not app_instance: return
    try:
        with app_instance.app_context():
            groups = []
            with db.engine.connect() as conn:
                rows = conn.execute(text("SELECT group_name FROM accounts_cache")).fetchall()
                groups = [r[0] for r in rows]
            if not groups: groups = services.get_sheet_names()
            
            for g in groups:
                items = fetch_and_calculate_for_group(g)
                data_str = json.dumps(items)
                curr_time = time.time()
                for _ in range(5):
                    try:
                        with db.engine.connect() as conn:
                            exists = conn.execute(text("SELECT 1 FROM pending_cache WHERE group_name=:g"), {"g": g}).scalar()
                            if exists: conn.execute(text("UPDATE pending_cache SET data=:d, updated_at=:u WHERE group_name=:g"), {"g": g, "d": data_str, "u": curr_time})
                            else: conn.execute(text("INSERT INTO pending_cache (group_name, data, updated_at) VALUES (:g, :d, :u)"), {"g": g, "d": data_str, "u": curr_time})
                            conn.commit()
                        break
                    except Exception as e:
                        if 'locked' in str(e).lower(): time.sleep(1)
                        else: break
            
            process_and_track_pairs()
            db.session.remove()
    except Exception as e:
        print(f"Lỗi chạy Cronjob Pending: {e}")

def init_pending_db():
    global db_initialized, app_instance
    if not app_instance:
        app_instance = current_app._get_current_object()
        
    if db_initialized: return
    
    for attempt in range(5):
        try:
            with db.engine.connect() as conn:
                conn.execute(text("PRAGMA journal_mode=WAL;"))
                
                try: conn.execute(text("ALTER TABLE currency_margin ADD COLUMN note VARCHAR(255) DEFAULT '';")); conn.commit()
                except: pass
                try: conn.execute(text("ALTER TABLE currency_margin ADD COLUMN max_top_sell INTEGER DEFAULT 5;")); conn.commit()
                except: pass
                try: conn.execute(text("ALTER TABLE currency_margin ADD COLUMN margin_share_pct FLOAT DEFAULT 50.0;")); conn.commit()
                except: pass
                
                # CẬP NHẬT CỘT MỚI: LUẬT TỐI THƯỢNG Z
                try: conn.execute(text("ALTER TABLE setting ADD COLUMN scam_exempt_volume FLOAT DEFAULT 50000.0;")); conn.commit()
                except: pass
                try: conn.execute(text("ALTER TABLE setting ADD COLUMN scam_exempt_avg FLOAT DEFAULT 500.0;")); conn.commit()
                except: pass
                try: conn.execute(text("ALTER TABLE setting ADD COLUMN scam_exempt_z FLOAT DEFAULT 500000.0;")); conn.commit()
                except: pass
                
                # CẬP NHẬT CỘT MỚI: CẤP ĐỘ 2 MÀU TÍM
                try: conn.execute(text("ALTER TABLE setting ADD COLUMN scam_spike_percent_tier2 FLOAT DEFAULT 1000.0;")); conn.commit()
                except: pass
                
                conn.execute(text("CREATE TABLE IF NOT EXISTS pending_cache (group_name TEXT PRIMARY KEY, data TEXT, updated_at REAL)"))
                conn.execute(text("CREATE TABLE IF NOT EXISTS pending_config (id INTEGER PRIMARY KEY, cron_seconds INTEGER)"))
                res = conn.execute(text("SELECT COUNT(*) FROM pending_config")).scalar()
                if res == 0: conn.execute(text("INSERT INTO pending_config (id, cron_seconds) VALUES (1, 30)"))
                
                conn.execute(text("CREATE TABLE IF NOT EXISTS accounts_cache (group_name TEXT PRIMARY KEY, accounts_data TEXT, updated_at REAL)"))
                conn.execute(text("CREATE TABLE IF NOT EXISTS accounts_config (id INTEGER PRIMARY KEY, cron_minutes INTEGER)"))
                res_acc = conn.execute(text("SELECT COUNT(*) FROM accounts_config")).scalar()
                if res_acc == 0: conn.execute(text("INSERT INTO accounts_config (id, cron_minutes) VALUES (1, 60)"))
                
                conn.execute(text("CREATE TABLE IF NOT EXISTS pending_order_prices (order_id TEXT PRIMARY KEY, prev_expected_sell_price REAL, updated_at REAL)"))
                conn.execute(text("CREATE TABLE IF NOT EXISTS payment_filters (currency TEXT PRIMARY KEY, disabled_payments TEXT)"))
                conn.execute(text("CREATE TABLE IF NOT EXISTS order_kyc_cache (order_id TEXT PRIMARY KEY, kyc_country_code TEXT, updated_at REAL)"))
                
                try: conn.execute(text("ALTER TABLE order_kyc_cache ADD COLUMN extra_stats TEXT")); conn.commit()
                except: pass
                
                conn.execute(text("CREATE TABLE IF NOT EXISTS internal_uids_cache (id INTEGER PRIMARY KEY, uids_data TEXT, updated_at REAL)"))
                conn.execute(text("CREATE TABLE IF NOT EXISTS order_history (order_id TEXT PRIMARY KEY, raw_data TEXT, status TEXT, updated_at REAL)"))
                
                conn.commit()
            
            with db.engine.connect() as conn:
                sec = conn.execute(text("SELECT cron_seconds FROM pending_config WHERE id=1")).scalar()
                acc_min = conn.execute(text("SELECT cron_minutes FROM accounts_config WHERE id=1")).scalar()
            
            try:
                scheduler.add_job(id='pending_job', func=pending_job_task, trigger='interval', seconds=sec, replace_existing=True)
                scheduler.add_job(id='accounts_job', func=accounts_job_task, trigger='interval', minutes=acc_min, replace_existing=True)
            except Exception:
                pass
                
            db_initialized = True
            
            def start_initial_accounts_sync():
                time.sleep(3)
                accounts_job_task()
            threading.Thread(target=start_initial_accounts_sync).start()
            
            break 
            
        except Exception as e:
            if 'locked' in str(e).lower():
                time.sleep(0.5) 
            else:
                print("Lỗi khởi tạo DB Pending:", e)
                break

def background_save_cron(sec, acc_min, app_obj):
    with app_obj.app_context():
        for _ in range(10):
            try:
                with db.engine.connect() as conn:
                    conn.execute(text("PRAGMA journal_mode=WAL;"))
                    conn.execute(text("UPDATE pending_config SET cron_seconds = :sec WHERE id=1"), {"sec": sec})
                    conn.execute(text("UPDATE accounts_config SET cron_minutes = :min WHERE id=1"), {"min": acc_min})
                    conn.commit()
                break
            except Exception as e:
                if 'locked' in str(e).lower(): time.sleep(1)
                else: break
        try: scheduler.reschedule_job('pending_job', trigger='interval', seconds=sec)
        except Exception: scheduler.add_job(id='pending_job', func=pending_job_task, trigger='interval', seconds=sec, replace_existing=True)
        try: scheduler.reschedule_job('accounts_job', trigger='interval', minutes=acc_min)
        except Exception: scheduler.add_job(id='accounts_job', func=accounts_job_task, trigger='interval', minutes=acc_min, replace_existing=True)