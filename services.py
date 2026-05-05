import time, hmac, hashlib, json, requests, random, re, math, concurrent.futures, datetime
from sqlalchemy import cast, Float, or_, text
from extensions import db
from models import Market, CurrencyMargin, Setting, P2PData, APIAccount, OptimalPrice
from payment_methods import PAYMENT_METHODS

BASE_URL = "https://api.bybit.com"
APPS_SCRIPT_URL = "https://script.google.com/macros/s/AKfycbxEGL7rgE4cN0KWaUoCmY9lqN13Iy_Bh1ScWqv9BjnFwayp8FJkl3kJqnNAX4LWY7WYSA/exec"
PROXY_USER = "proxyadminz"
PROXY_PASS = "ambition20"
PROXY_HOST = "82.24.73.237"
PROXY_PORT = "6443"
PROXY_URL = f"http://{PROXY_USER}:{PROXY_PASS}@{PROXY_HOST}:{PROXY_PORT}"
PROXIES = {"http": PROXY_URL, "https": PROXY_URL}

API_POOL = []
WP_CONFIG_CACHE = []
WP_CONFIG_LAST_FETCH = 0
WP_CONFIG_LAST_UPDATE_STR = "Chưa có dữ liệu"
SHEET_NAMES_CACHE = []
SHEET_NAMES_LAST_FETCH = 0
ACCOUNTS_CACHE = {}
ACCOUNTS_CACHE_TIME = {}

def get_utc7_time_str():
    return (datetime.datetime.utcnow() + datetime.timedelta(hours=7)).strftime('%d/%m/%Y %H:%M:%S')

def load_api_from_db():
    global API_POOL
    accounts = APIAccount.query.all()
    if accounts:
        API_POOL = [{'api_key': acc.api_key, 'api_secret': acc.api_secret} for acc in accounts]
        return True
    return False

def refresh_api_pool():
    global API_POOL
    try:
        res = requests.get(f"{APPS_SCRIPT_URL}?action=list_sheets", timeout=30).json()
        if res.get('status') != 'success': return False
        sheets = [s['name'] for s in res.get('sheets', []) if re.match(r'^bb\d+$', s['name'], re.IGNORECASE)]
        random.shuffle(sheets)
        new_pool = []
        for sheet in sheets:
            data_res = requests.get(f"{APPS_SCRIPT_URL}?sheet={sheet}", timeout=30).json()
            for row in data_res.get('data', []):
                if 'bybit' in str(row.get('platform', '')).lower():
                    api, secret = str(row.get('api3', '')).strip(), str(row.get('secret3', '')).strip()
                    if api and secret:
                        new_pool.append({'api_key': api, 'api_secret': secret})
        if new_pool:
            API_POOL = new_pool
            db.session.query(APIAccount).delete()
            for acc in new_pool:
                db.session.add(APIAccount(api_key=acc['api_key'], api_secret=acc['api_secret']))
            db.session.commit()
            return True
    except: pass
    return False

def init_api_pool():
    if not load_api_from_db(): refresh_api_pool()

# ==========================================
# CƠ CHẾ ĐỒNG BỘ MỚI (TỰ ĐỘNG NẠP APP CONTEXT ĐỂ TRÁNH LỖI DB)
# ==========================================
def get_app_context():
    """Hàm tự động moi App Context của Flask ra để Database hoạt động được"""
    try:
        from flask import current_app
        current_app.name 
        return current_app.app_context()
    except: pass
    try:
        from tasks import app_instance
        if app_instance: return app_instance.app_context()
    except: pass
    return None

def get_sheet_names(force=False):
    global SHEET_NAMES_CACHE, SHEET_NAMES_LAST_FETCH
    current_time = time.time()
    if not force and SHEET_NAMES_CACHE and (current_time - SHEET_NAMES_LAST_FETCH < 600):
        return SHEET_NAMES_CACHE
    
    if not force:
        try:
            ctx = get_app_context()
            if ctx:
                with ctx:
                    with db.engine.connect() as conn:
                        rows = conn.execute(text("SELECT group_name FROM accounts_cache ORDER BY group_name ASC")).fetchall()
                        if rows:
                            groups = [r[0] for r in rows if re.match(r'^(bb|sp)\d+$', r[0], re.IGNORECASE)]
                            if groups:
                                SHEET_NAMES_CACHE = groups
                                return groups
        except: pass

    print("[Google API] Đang gọi Google Script để lấy danh sách Nhóm...")
    try:
        res = requests.get(f"{APPS_SCRIPT_URL}?action=list_sheets", timeout=15).json()
        if res.get('status') == 'success':
            SHEET_NAMES_CACHE = [s['name'] for s in res.get('sheets', []) if re.match(r'^(bb|sp)\d+$', s['name'], re.IGNORECASE)]
            SHEET_NAMES_LAST_FETCH = current_time
            print(f"[Google API] -> THÀNH CÔNG: Lấy được {len(SHEET_NAMES_CACHE)} nhóm.")
        else:
            print(f"[Google API] -> LỖI API GOOGLE: {res}")
    except Exception as e: 
        print(f"[Google API] -> LỖI MẠNG (list_sheets): {str(e)}")
        
    return SHEET_NAMES_CACHE

def get_accounts_by_sheet(sheet_name, force=False):
    global ACCOUNTS_CACHE, ACCOUNTS_CACHE_TIME
    current_time = time.time()
    if not force and sheet_name in ACCOUNTS_CACHE and (current_time - ACCOUNTS_CACHE_TIME.get(sheet_name, 0) < 600):
        return ACCOUNTS_CACHE[sheet_name]
    
    if not force:
        try:
            ctx = get_app_context()
            if ctx:
                with ctx:
                    with db.engine.connect() as conn:
                        row = conn.execute(text("SELECT accounts_data FROM accounts_cache WHERE group_name=:g"), {"g": sheet_name}).fetchone()
                        if row and row[0]:
                            accounts = json.loads(row[0])
                            ACCOUNTS_CACHE[sheet_name] = accounts
                            return accounts
        except: pass
        
    accounts = []
    print(f"[Google API] Đang tải danh sách tài khoản từ nhóm '{sheet_name}'...")
    try:
        start_t = time.time()
        data_res = requests.get(f"{APPS_SCRIPT_URL}?sheet={sheet_name}", timeout=15).json()
        for idx, row in enumerate(data_res.get('data', [])):
            if 'bybit' in str(row.get('platform', '')).lower():
                api = str(row.get('api3', '')).strip()
                secret = str(row.get('secret3', '')).strip()
                acc_name = str(row.get('name', row.get('email', f'Tài khoản {idx+1}'))).strip()
                if api and secret:
                    accounts.append({'id': f"{sheet_name}_{idx}", 'email': acc_name, 'api_key': api, 'api_secret': secret})
        
        ACCOUNTS_CACHE[sheet_name] = accounts
        ACCOUNTS_CACHE_TIME[sheet_name] = current_time
        print(f"[Google API] -> '{sheet_name}': OK! ({len(accounts)} tài khoản) - Mất {time.time() - start_t:.2f} giây")

        try:
            ctx = get_app_context()
            if ctx:
                with ctx:
                    for _ in range(5):
                        try:
                            with db.engine.connect() as conn:
                                conn.execute(text("PRAGMA journal_mode=WAL;"))
                                conn.execute(text("CREATE TABLE IF NOT EXISTS accounts_cache (group_name TEXT PRIMARY KEY, accounts_data TEXT, updated_at REAL)"))
                                conn.execute(text("INSERT OR REPLACE INTO accounts_cache (group_name, accounts_data, updated_at) VALUES (:g, :d, :u)"), {"g": sheet_name, "d": json.dumps(accounts), "u": current_time})
                                conn.commit()
                            break
                        except Exception as db_e:
                            if 'locked' in str(db_e).lower(): time.sleep(0.5)
                            else: break
        except: pass

    except Exception as e: 
        print(f"[Google API] -> LỖI TẠI NHÓM '{sheet_name}': {str(e)}")
        
    return accounts

def fetch_wp_market_config(force=False):
    global WP_CONFIG_CACHE, WP_CONFIG_LAST_FETCH, WP_CONFIG_LAST_UPDATE_STR
    current_time = time.time()
    if not force and WP_CONFIG_CACHE and (current_time - WP_CONFIG_LAST_FETCH < 300):
        return WP_CONFIG_CACHE
    
    disabled_dict = {}
    try:
        with db.engine.connect() as conn:
            conn.execute(text("CREATE TABLE IF NOT EXISTS payment_filters (currency TEXT PRIMARY KEY, disabled_payments TEXT)"))
            rows = conn.execute(text("SELECT currency, disabled_payments FROM payment_filters")).fetchall()
            for r in rows: disabled_dict[str(r[0])] = str(r[1]).split(',') if r[1] else []
    except Exception as e: pass

    url = f"https://nexcom.com.vn/wp-json/bpd/v1/market-config?nocache={int(time.time())}"
    headers = {"X-API-Key": "tdamz127_secret"}
    wp_data_list = []
    seen_configs = set()
    try:
        response = requests.get(url, headers=headers, timeout=10)
        if response.status_code == 200:
            res_json = response.json()
            if res_json.get("success"):
                for cfg_key, cfg_val in res_json.get("data", {}).items():
                    for pair in cfg_val.get("pairs", []):
                        fiat = pair.get("fiat", "")
                        coin = pair.get("coin", "")
                        raw_payments = pair.get("payments", [])
                        mapped_payments = [PAYMENT_METHODS.get(str(p), str(p)) for p in raw_payments]
                        sorted_payments = tuple(sorted(mapped_payments))
                        if (fiat, coin, sorted_payments) not in seen_configs:
                            seen_configs.add((fiat, coin, sorted_payments))
                            disabled_for_fiat = disabled_dict.get(fiat, [])
                            active_payments = [p for p in sorted_payments if p not in disabled_for_fiat]
                            wp_data_list.append({"fiat": fiat, "coin": coin, "payments_mapped": list(sorted_payments), "payments_active": active_payments})
    except: pass
    
    wp_data_list.sort(key=lambda x: x['fiat'])
    if wp_data_list:
        WP_CONFIG_CACHE = wp_data_list
        WP_CONFIG_LAST_FETCH = current_time
        WP_CONFIG_LAST_UPDATE_STR = get_utc7_time_str()
    return wp_data_list

def fetch_bybit_page(currency, side, api_key, api_secret, page="1"):
    url = BASE_URL + "/v5/p2p/item/online"
    timestamp = str(int(time.time() * 1000))
    recv_window = "5000"
    payload = {"tokenId": "USDT", "currencyId": currency, "side": str(side), "size": "300", "page": str(page)}
    payload_str = json.dumps(payload)
    param_str = timestamp + api_key + recv_window + payload_str
    signature = hmac.new(bytes(api_secret, "utf-8"), param_str.encode("utf-8"), hashlib.sha256).hexdigest()
    headers = {'X-BAPI-API-KEY': api_key, 'X-BAPI-SIGN': signature, 'X-BAPI-TIMESTAMP': timestamp, 'X-BAPI-RECV-WINDOW': recv_window, 'Content-Type': 'application/json', 'User-Agent': 'Mozilla/5.0'}
    try: return requests.post(url, headers=headers, data=payload_str, proxies=PROXIES, timeout=10).json()
    except: return None

def robust_fetch_single_page(currency, side, page="1"):
    global API_POOL
    local_pool = API_POOL.copy()
    random.shuffle(local_pool)
    for account in local_pool:
        data = fetch_bybit_page(currency, side, account['api_key'], account['api_secret'], page)
        if data and (str(data.get("retCode")) == "0" or str(data.get("ret_code")) == "0"): return data
    return None

def robust_fetch_all_multithreaded(currency, side):
    page_1_data = robust_fetch_single_page(currency, side, "1")
    if not page_1_data: return None
    items = page_1_data.get("result", {}).get("items", [])
    try: count = int(page_1_data.get("result", {}).get("count", len(items)))
    except: count = len(items)
    total_pages = math.ceil(count / 300)
    if total_pages > 1:
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
            future_to_page = {executor.submit(robust_fetch_single_page, currency, side, str(p)): p for p in range(2, total_pages + 1)}
            for future in concurrent.futures.as_completed(future_to_page):
                try:
                    p_data = future.result()
                    if p_data: items.extend(p_data.get("result", {}).get("items", []))
                except: pass
    page_1_data["result"]["items"] = items
    return page_1_data

def is_outlier(items, n_val, pct_val):
    if not items or len(items) < 3: return False
    prices = [float(x.price) for x in items[:10]] 
    top_gap = abs(prices[0] - prices[1])
    rest_gaps = [abs(prices[i] - prices[i+1]) for i in range(1, len(prices)-1)]
    avg_gap = sum(rest_gaps) / len(rest_gaps) if rest_gaps else 0
    min_gap_req = prices[1] * (pct_val / 100.0)
    if avg_gap > 0: return (top_gap > n_val * avg_gap) and (top_gap >= min_gap_req)
    else: return top_gap >= min_gap_req

def get_optimal_price_data(currency, payments_list):
    setting = Setting.query.first()
    threshold = setting.min_max_diff if setting else 0.0
    min_usdt_limit = setting.min_usdt_limit if setting else 0.0
    max_usdt_limit = setting.max_usdt_limit if setting else 0.0
    min_execute_rate = setting.min_execute_rate if setting else 0.0
    n_val = setting.outlier_n if setting and setting.outlier_n else 3.0
    pct_val = setting.outlier_percent if setting and setting.outlier_percent else 0.1
    max_top_sell = setting.max_top_sell if setting and setting.max_top_sell else 5
    global_alert_threshold = setting.alert_threshold if setting and setting.alert_threshold is not None else 0.5
    margin_share_pct = setting.margin_share_pct if setting and setting.margin_share_pct is not None else 50.0

    margin_record = CurrencyMargin.query.filter_by(currency=currency).first()
    target_margin = margin_record.margin if margin_record else 0.0
    current_alert_threshold = margin_record.alert_threshold if margin_record and margin_record.alert_threshold > 0 else global_alert_threshold
    
    if margin_record:
        if margin_record.max_top_sell is not None: max_top_sell = margin_record.max_top_sell
        if margin_record.margin_share_pct is not None: margin_share_pct = margin_record.margin_share_pct

    def get_filtered_items(side_val):
        q = P2PData.query.filter_by(currency=currency, side=side_val)
        if min_execute_rate > 0: 
            q = q.filter(cast(P2PData.recent_execute_rate, Float) >= min_execute_rate)
            
        raw_items = q.order_by(cast(P2PData.price, Float).asc() if side_val == '1' else cast(P2PData.price, Float).desc()).all()
        
        valid_items = []
        for item in raw_items:
            if payments_list:
                ad_payments = [p.strip() for p in str(item.payments).split(',')]
                has_exact_match = False
                for pp in payments_list:
                    if pp.strip() in ad_payments:
                        has_exact_match = True
                        break
                if not has_exact_match:
                    continue
                    
            try:
                price_val = float(str(item.price).replace(',', '').strip())
                min_a = float(str(item.min_amount).replace(',', '').strip())
                max_a = float(str(item.max_amount).replace(',', '').strip())
                
                if price_val > 0:
                    if min_usdt_limit > 0 and (min_a / price_val) > min_usdt_limit: continue
                    if max_usdt_limit > 0 and (max_a / price_val) < max_usdt_limit: continue
                    if threshold > 0 and ((max_a / price_val) - (min_a / price_val)) < threshold: continue
            except:
                continue 
                
            valid_items.append(item)
        return valid_items

    raw_sell_items = get_filtered_items('1')
    sell_outlier = is_outlier(raw_sell_items, n_val, pct_val)
    valid_sell = [item for i, item in enumerate(raw_sell_items) if not (i == 0 and sell_outlier)]
    
    raw_buy_items = get_filtered_items('0')
    buy_outlier = is_outlier(raw_buy_items, n_val, pct_val)
    valid_buy = [item for i, item in enumerate(raw_buy_items) if not (i == 0 and buy_outlier)]
    
    if not valid_sell and not valid_buy: return None
        
    sell_max_decimals = 0
    for item in valid_sell:
        p_str = str(item.price).strip()
        if '.' in p_str: sell_max_decimals = max(sell_max_decimals, len(p_str.split('.')[1].rstrip('0')))
    sell_tick = 10 ** (-sell_max_decimals) if sell_max_decimals > 0 else 1

    buy_max_decimals = 0
    for item in valid_buy:
        p_str = str(item.price).strip()
        if '.' in p_str: buy_max_decimals = max(buy_max_decimals, len(p_str.split('.')[1].rstrip('0')))
    buy_tick = 10 ** (-buy_max_decimals) if buy_max_decimals > 0 else 1

    N_sell = min(len(valid_sell), max_top_sell)
    opt_sell = 0
    sell_rank = 1
    
    if N_sell > 0:
        scenarios = []
        scenarios.append({'opt_sell': float(valid_sell[0].price), 'sell_rank': 1})
        for i in range(1, N_sell):
            p_prev = float(valid_sell[i-1].price)
            p_curr = float(valid_sell[i].price)
            test_sell = p_curr - sell_tick
            if test_sell < p_prev: test_sell = p_prev 
            scenarios.append({'opt_sell': test_sell, 'sell_rank': i + 1})
            
        m_val = target_margin / 100.0
        best_sc = None
        min_diff = float('inf')
        min_sum = float('inf')
        
        for sc in scenarios:
            t_sell = sc['opt_sell']
            t_sell_rank = sc['sell_rank']
            
            t_raw_buy = t_sell * (math.sqrt(m_val**2 + 1) - m_val) if t_sell > 0 else 0
            t_buy_rank = len(valid_buy) + 1
            
            for j, b_item in enumerate(valid_buy):
                if t_raw_buy >= float(b_item.price):
                    t_buy_rank = j + 1
                    break
            
            diff = abs(t_sell_rank - t_buy_rank)
            r_sum = t_sell_rank + t_buy_rank
            
            if diff < min_diff or (diff == min_diff and r_sum < min_sum):
                min_diff = diff
                min_sum = r_sum
                best_sc = sc
                
        if best_sc:
            opt_sell = best_sc['opt_sell']
            sell_rank = best_sc['sell_rank']
        
    opt_buy = 0
    buy_rank = 1
    actual_margin = 0.0
    orig_buy_rank = 1
    orig_sell_rank = sell_rank
    margin_used = 0.0
    margin_before_boost = 0.0
    is_boosted_val = False
    boost_log_str = ""
    
    if opt_sell > 0:
        m_val = target_margin / 100.0
        raw_buy = opt_sell * (math.sqrt(m_val**2 + 1) - m_val)
        buy_rank = len(valid_buy) + 1
        competitor_price = None
        for i, b_item in enumerate(valid_buy):
            if raw_buy >= float(b_item.price):
                buy_rank = i + 1
                competitor_price = float(b_item.price)
                break
        if competitor_price is not None:
            opt_buy = competitor_price + buy_tick
            if opt_buy > raw_buy: opt_buy = raw_buy
        else: opt_buy = raw_buy
        
        if (opt_sell * opt_buy) > 0:
            actual_margin = (((opt_sell**2) - (opt_buy**2)) / (2 * opt_sell * opt_buy)) * 100
        else: actual_margin = 0.0

        orig_buy_rank = buy_rank
        orig_sell_rank = sell_rank
        margin_before_boost = actual_margin

        if margin_before_boost > target_margin and target_margin > 0 and margin_share_pct > 0:
            is_boosted_val = True
            excess = margin_before_boost - target_margin
            allowed_spend = excess * (margin_share_pct / 100.0)
            min_accepted_margin = margin_before_boost - allowed_spend
            
            buy_locked = (buy_rank <= 1)
            sell_locked = (sell_rank <= 1)
            buy_fail_msg = ""
            sell_fail_msg = ""
            
            while not (buy_locked and sell_locked):
                if not buy_locked and not sell_locked:
                    if buy_rank >= sell_rank: side = 'BUY'
                    else: side = 'SELL'
                elif not buy_locked: side = 'BUY'
                else: side = 'SELL'
                    
                if side == 'BUY':
                    target_rank = buy_rank - 1
                    if target_rank < 1:
                        buy_locked = True
                        continue
                    competitor = valid_buy[target_rank - 1]
                    opt_buy_test = float(competitor.price) + buy_tick
                    test_margin = 0.0
                    if (opt_sell * opt_buy_test) > 0:
                        test_margin = (((opt_sell**2) - (opt_buy_test**2)) / (2 * opt_sell * opt_buy_test)) * 100
                    if test_margin >= min_accepted_margin:
                        opt_buy = opt_buy_test
                        buy_rank = target_rank
                        if buy_rank == 1: buy_locked = True
                    else: 
                        buy_locked = True
                        cost = margin_before_boost - test_margin
                        buy_fail_msg = f"Cần tốn {cost:.3f}% quỹ để lên Top {target_rank}, nhưng quỹ tối đa chỉ có {allowed_spend:.3f}%"
                else:
                    target_rank = sell_rank - 1
                    if target_rank < 1:
                        sell_locked = True
                        continue
                    competitor = valid_sell[target_rank - 1]
                    opt_sell_test = float(competitor.price) - sell_tick
                    test_margin = 0.0
                    if (opt_sell_test * opt_buy) > 0:
                        test_margin = (((opt_sell_test**2) - (opt_buy**2)) / (2 * opt_sell_test * opt_buy)) * 100
                    if test_margin >= min_accepted_margin:
                        opt_sell = opt_sell_test
                        sell_rank = target_rank
                        if sell_rank == 1: sell_locked = True
                    else: 
                        sell_locked = True
                        cost = margin_before_boost - test_margin
                        sell_fail_msg = f"Cần tốn {cost:.3f}% quỹ để lên Top {target_rank}, nhưng quỹ tối đa chỉ có {allowed_spend:.3f}%"

            if (opt_sell * opt_buy) > 0:
                actual_margin = (((opt_sell**2) - (opt_buy**2)) / (2 * opt_sell * opt_buy)) * 100
            if margin_before_boost > actual_margin:
                margin_used = margin_before_boost - actual_margin

            buy_msg = ""
            if buy_rank == orig_buy_rank:
                if buy_rank == 1: buy_msg = "Đã ở Top 1"
                else: buy_msg = f"Giữ nguyên Top {buy_rank} ({buy_fail_msg})"
            else:
                if buy_rank == 1: buy_msg = "Đã dùng quỹ để leo thành công lên Top 1"
                else: buy_msg = f"Đã dùng quỹ leo lên Top {buy_rank} ({buy_fail_msg})"
                
            sell_msg = ""
            if sell_rank == orig_sell_rank:
                if sell_rank == 1: sell_msg = "Đã ở Top 1"
                else: sell_msg = f"Giữ nguyên Top {sell_rank} ({sell_fail_msg})"
            else:
                if sell_rank == 1: sell_msg = "Đã dùng quỹ để leo thành công lên Top 1"
                else: sell_msg = f"Đã dùng quỹ leo lên Top {sell_rank} ({sell_fail_msg})"
            boost_log_str = f"MUA: {buy_msg} | BÁN: {sell_msg}"
            
        else:
            is_boosted_val = True
            if target_margin <= 0:
                boost_log_str = "Chưa cài đặt Lợi nhuận TC, hệ thống không chạy Auto-Boost."
            elif margin_before_boost < target_margin:
                boost_log_str = f"MUA: Giữ nguyên Top {orig_buy_rank} | BÁN: Giữ nguyên Top {orig_sell_rank} (Thị trường rỗng: Lợi nhuận gộp {margin_before_boost:.2f}% đang thấp hơn TC {target_margin}%)"
            else:
                boost_log_str = f"MUA: Giữ nguyên Top {orig_buy_rank} | BÁN: Giữ nguyên Top {orig_sell_rank} (Lợi nhuận vừa khít, không có quỹ dư để leo Top)"

    sell_price_str = f"{int(opt_sell):,}" if sell_max_decimals == 0 else f"{opt_sell:,.{sell_max_decimals}f}" if opt_sell > 0 else "N/A"
    buy_price_str = f"{int(opt_buy):,}" if buy_max_decimals == 0 else f"{opt_buy:,.{buy_max_decimals}f}" if opt_buy > 0 else "N/A"
    
    raw_sells = P2PData.query.filter_by(currency=currency, side='1').order_by(cast(P2PData.price, Float).asc()).all()
    raw_sell_rank = 1
    for s in raw_sells:
        if opt_sell <= float(s.price): break
        raw_sell_rank += 1
        
    raw_buys = P2PData.query.filter_by(currency=currency, side='0').order_by(cast(P2PData.price, Float).desc()).all()
    raw_buy_rank = 1
    for b in raw_buys:
        if opt_buy >= float(b.price): break
        raw_buy_rank += 1
        
    payments_str = "|".join(sorted(payments_list))
    record = OptimalPrice.query.filter_by(currency=currency, payments=payments_str).first()
    prev_sell = record.prev_sell_price if record else 0.0
    prev_buy = record.prev_buy_price if record else 0.0
    
    buy_change_pct = ((opt_buy - prev_buy) / prev_buy * 100) if prev_buy > 0 and opt_buy > 0 else 0.0
    sell_change_pct = ((opt_sell - prev_sell) / prev_sell * 100) if prev_sell > 0 and opt_sell > 0 else 0.0
    buy_alert = True if (prev_buy > 0 and abs(buy_change_pct) >= current_alert_threshold) else False
    sell_alert = True if (prev_sell > 0 and abs(sell_change_pct) >= current_alert_threshold) else False

    return {
        "currency": currency, "payments": payments_list,
        "sell_price": sell_price_str, "sell_price_raw": opt_sell, 
        "sell_change_pct": round(sell_change_pct, 3), "sell_alert": sell_alert,
        "sell_rank": sell_rank if valid_sell else "-", "raw_sell_rank": raw_sell_rank,
        "buy_price": buy_price_str, "buy_price_raw": opt_buy, 
        "buy_change_pct": round(buy_change_pct, 3), "buy_alert": buy_alert,
        "buy_rank": buy_rank if valid_buy else "-", "raw_buy_rank": raw_buy_rank,
        "target_margin": target_margin, "actual_margin": f"{actual_margin:.2f}",
        "orig_buy_rank": orig_buy_rank, "orig_sell_rank": orig_sell_rank,
        "margin_used": f"{margin_used:.3f}", "is_boosted": is_boosted_val,
        "old_margin": f"{margin_before_boost:.2f}", "boost_reason": boost_log_str
    }

def background_job(app):
    with app.app_context():
        global API_POOL
        if not API_POOL: init_api_pool()
        if not API_POOL: return
        wp_data = fetch_wp_market_config(force=True)
        if wp_data:
            wp_fiats = set([item['fiat'].upper().strip() for item in wp_data if item.get('fiat')])
            all_markets = Market.query.all()
            for m in all_markets:
                if m.currency in wp_fiats: m.is_auto = True; m.is_active = True
                elif m.is_auto: m.is_auto = False
            existing_fiats = [m.currency for m in all_markets]
            for fiat in wp_fiats:
                if fiat not in existing_fiats: db.session.add(Market(currency=fiat, is_active=True, is_auto=True))
            db.session.commit()
        active_markets = Market.query.filter_by(is_active=True).all()
        if not active_markets: return
        for row in wp_data:
            currency = row['fiat']
            payments = row['payments_active']
            payments_str = "|".join(sorted(payments))
            old_res = get_optimal_price_data(currency, payments)
            old_buy = old_res['buy_price_raw'] if old_res else 0.0
            old_sell = old_res['sell_price_raw'] if old_res else 0.0
            record = OptimalPrice.query.filter_by(currency=currency, payments=payments_str).first()
            if not record:
                record = OptimalPrice(currency=currency, payments=payments_str, prev_buy_price=old_buy, prev_sell_price=old_sell)
                db.session.add(record)
            else:
                if old_buy > 0: record.prev_buy_price = old_buy
                if old_sell > 0: record.prev_sell_price = old_sell
        db.session.commit()
        db.session.query(P2PData).delete()
        success_count = 0
        for market in active_markets:
            for side in ['0', '1']:
                data = robust_fetch_all_multithreaded(market.currency, side)
                if data:
                    success_count += 1
                    items = data.get("result", {}).get("items", [])
                    records = []
                    fetch_time = get_utc7_time_str()
                    for item in items:
                        raw_payments = item.get("payments", [])
                        mapped_payments = [PAYMENT_METHODS.get(str(p), str(p)) for p in raw_payments]
                        payments_str = ", ".join(mapped_payments) if mapped_payments else "Bank Transfer"
                        records.append(P2PData(currency=market.currency, side=side, advertiser=item.get("nickName"), recent_order_num=str(item.get("recentOrderNum", "")), recent_execute_rate=str(item.get("recentExecuteRate", "")), price=str(item.get("price")), min_amount=str(item.get("minAmount")), max_amount=str(item.get("maxAmount")), payments=payments_str))
                    db.session.bulk_save_objects(records)
        if success_count == 0:
            API_POOL.clear()
            db.session.query(APIAccount).delete()
        db.session.commit()


FIAT_TOLERANCES = {
    "TRY": 42.0, "VND": 1000.0, "KZT": 500.0, "JPY": 160.0, "CZK": 24.0,
    "EUR": 1.0, "PLN": 5.0, "AUD": 2.0, "UAH": 40.0, "USD": 0.5
}

def get_fiat_tolerance(currency):
    if not currency: return 0.0
    return FIAT_TOLERANCES.get(currency.upper(), 0.0)

def fetch_personal_ads(api_key, api_secret, email="Unknown"):
    import time
    import json
    import hmac
    import hashlib
    import requests
    import datetime as safe_dt  # Dùng tên riêng để không xung đột với code cũ của bạn
    
    url = BASE_URL + "/v5/p2p/item/personal/list"
    timestamp = str(int(time.time() * 1000))
    recv_window = "5000"
    
    # BỎ TẤT CẢ THAM SỐ, ĐỂ RỖNG {} Y NHƯ TÀI LIỆU CỦA BYBIT YÊU CẦU
    payload = {}
    payload_str = json.dumps(payload)
    
    param_str = timestamp + api_key + recv_window + payload_str
    signature = hmac.new(bytes(api_secret, "utf-8"), param_str.encode("utf-8"), hashlib.sha256).hexdigest()
    
    headers = {
        'X-BAPI-API-KEY': api_key,
        'X-BAPI-SIGN': signature,
        'X-BAPI-TIMESTAMP': timestamp,
        'X-BAPI-RECV-WINDOW': recv_window,
        'Content-Type': 'application/json',
        'User-Agent': 'Mozilla/5.0'
    }
    
    # --- TẠO CHUỖI THỜI GIAN UTC+7 ---
    try:
        tz_vn = safe_dt.timezone(safe_dt.timedelta(hours=7))
        t_str = safe_dt.datetime.now(tz_vn).strftime('%H:%M:%S')
    except:
        t_str = time.strftime('%H:%M:%S') # Dự phòng
        
    print(f"[{t_str}] [My Ads] Đang gọi API Bybit qua Proxy cho tài khoản: {email}")
    try:
        res = requests.post(url, headers=headers, data=payload_str, proxies=PROXIES, timeout=15)
        data = res.json()
        if str(data.get("retCode", data.get("ret_code"))) == "0":
            items = data.get("result", {}).get("items", [])
            print(f"[{t_str}] [My Ads] -> THÀNH CÔNG: Lấy được {len(items)} quảng cáo từ {email}")
            return items
        else:
            print(f"[{t_str}] [My Ads] -> LỖI API ({email}): {data.get('retMsg', data)}")
    except Exception as e:
        print(f"[{t_str}] [My Ads] -> LỖI KẾT NỐI ({email}): {str(e)}")
    return []
    
def get_all_sheets_bb_and_sp(force=False):
    """Lấy danh sách sheet có dùng Cache (Tối ưu tốc độ)"""
    sheets = get_sheet_names(force=force)
    return [s for s in sheets if re.match(r'^(bb|sp)\d+$', s, re.IGNORECASE)]

def force_update_all_accounts():
    print("\n" + "="*60)
    print("[Sync] BẮT ĐẦU CẬP NHẬT TOÀN BỘ TỪ GOOGLE SHEETS (ĐA LUỒNG SIÊU TỐC)")
    try:
        total_start = time.time()
        valid_sheets = get_all_sheets_bb_and_sp(force=True)
        print(f"[Sync] Tổng cộng có {len(valid_sheets)} nhóm cần đồng bộ.")
        
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
            futures = [executor.submit(get_accounts_by_sheet, sheet, True) for sheet in valid_sheets]
            concurrent.futures.wait(futures)
        
        sync_time = get_utc7_time_str()
        
        try:
            app_ctx = get_app_context()
            if app_ctx:
                with app_ctx:
                    for _ in range(10): 
                        try:
                            with db.engine.connect() as conn:
                                conn.execute(text("PRAGMA journal_mode=WAL;"))
                                conn.execute(text("CREATE TABLE IF NOT EXISTS app_system_flags (flag_name TEXT PRIMARY KEY, flag_value TEXT)"))
                                conn.execute(text("INSERT OR REPLACE INTO app_system_flags (flag_name, flag_value) VALUES ('last_accounts_sync', :val)"), {"val": sync_time})
                                conn.commit()
                            break
                        except Exception as inner_e:
                            if 'locked' in str(inner_e).lower():
                                time.sleep(1)
                            else:
                                print(f"[Sync DB Lỗi] Bỏ qua lỗi: {str(inner_e)}")
                                break
            else:
                print("[Sync DB Lỗi] Working outside of application context.")
        except Exception as db_e:
            print(f"[Sync DB Lỗi] Lỗi tổng: {str(db_e)}")

        print(f"[Sync] HOÀN TẤT ĐỒNG BỘ LÚC {sync_time}")
        print(f"[Sync] TỔNG THỜI GIAN CHẠY: {time.time() - total_start:.2f} giây")
        print("="*60 + "\n")
        return valid_sheets
    except Exception as e:
        print(f"[Sync] LỖI NGHIÊM TRỌNG KHI ĐỒNG BỘ: {str(e)}")
        return []

def hourly_sync_thread():
    """Luồng đếm ngược chạy ngầm: Cứ đúng tròn giờ (phút 00) sẽ cập nhật"""
    import time, datetime
    
    for _ in range(15):
        if get_app_context(): break
        time.sleep(1)
        
    print("[Sync Thread] Đang chạy đồng bộ lần đầu tiên ngay khi mở App...")
    try: force_update_all_accounts()
    except Exception as e: print(f"[Sync Thread] Lỗi lần đầu: {str(e)}")
    
    while True:
        now = datetime.datetime.now()
        next_hour = (now + datetime.timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
        sleep_seconds = (next_hour - now).total_seconds()
        
        print(f"[Sync Thread] Lần đồng bộ tiếp theo sẽ diễn ra sau {int(sleep_seconds)} giây nữa (Lúc tròn giờ).")
        time.sleep(sleep_seconds)
        
        try: force_update_all_accounts()
        except: pass

import threading
threading.Thread(target=hourly_sync_thread, daemon=True).start()