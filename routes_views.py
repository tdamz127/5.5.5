import json, math
from flask import render_template, request, jsonify, render_template_string, session
from sqlalchemy import text, cast, Float
from extensions import db
from models import Market, CurrencyMargin, Setting, P2PData
import services
from payment_methods import PAYMENT_METHODS
from constants import FIAT_COUNTRY_MAP
from utils import FakePagination
from routes import main_bp

BOT_SECRET_KEY = 'ijfhew864932hnvbu1268nf@'

@main_bp.route('/overview')
def overview_page():
    wp_data = services.fetch_wp_market_config()
    setting = Setting.query.first()
    results = []
    for row in wp_data:
        res = services.get_optimal_price_data(row['fiat'], row['payments_active'])
        if res:
            results.append(res)
        else:
            results.append({
                "currency": row['fiat'], 
                "payments": row['payments_active'], 
                "sell_price": "N/A", 
                "sell_change_pct": 0.0, 
                "sell_alert": False, 
                "sell_rank": "-", 
                "raw_sell_rank": "-", 
                "buy_price": "N/A", 
                "buy_change_pct": 0.0, 
                "buy_alert": False, 
                "buy_rank": "-", 
                "raw_buy_rank": "-"
            })
            
    return render_template('overview.html', 
                           results=results, 
                           setting=setting, 
                           wp_last_update=services.WP_CONFIG_LAST_UPDATE_STR)

@main_bp.route('/overview_ajax')
def overview_ajax():
    wp_data = services.fetch_wp_market_config()
    results = []
    for row in wp_data:
        res = services.get_optimal_price_data(row['fiat'], row['payments_active'])
        if res:
            results.append(res)
        else:
            results.append({
                "currency": row['fiat'], 
                "payments": row['payments_active'], 
                "sell_price": "N/A", 
                "sell_change_pct": 0.0, 
                "sell_alert": False, 
                "sell_rank": "-", 
                "raw_sell_rank": "-", 
                "buy_price": "N/A", 
                "buy_change_pct": 0.0, 
                "buy_alert": False, 
                "buy_rank": "-", 
                "raw_buy_rank": "-"
            })
    
    tbody_html = """
    {% for row in results %}
    <tr class="flash-update">
        <td><b class="text-dark fs-6">{{ row.currency }}</b></td>
        <td class="text-start ps-4">
            {% for p in row.payments %}
                <span class="badge-payment">{{ p }}</span>
            {% endfor %}
        </td>
        <!-- MUA -->
        <td><b class="text-success fs-6">{{ row.buy_price }}</b></td>
        <td>
            {% if row.buy_change_pct > 0 %}<span class="text-success small fw-bold" style="font-size: 0.85rem;">▲ +{{ row.buy_change_pct }}%</span>
            {% elif row.buy_change_pct < 0 %}<span class="text-danger small fw-bold" style="font-size: 0.85rem;">▼ {{ row.buy_change_pct }}%</span>
            {% else %}<span class="text-muted fw-bold" style="font-size: 0.85rem;">➖</span>{% endif %}
        </td>
        <td><span class="badge bg-success">{{ row.buy_rank }}</span></td>
        <td><span class="badge bg-secondary">{{ row.raw_buy_rank }}</span></td>
        
        <!-- BÁN -->
        <td><b class="text-danger fs-6">{{ row.sell_price }}</b></td>
        <td>
            {% if row.sell_change_pct > 0 %}<span class="text-success small fw-bold" style="font-size: 0.85rem;">▲ +{{ row.sell_change_pct }}%</span>
            {% elif row.sell_change_pct < 0 %}<span class="text-danger small fw-bold" style="font-size: 0.85rem;">▼ {{ row.sell_change_pct }}%</span>
            {% else %}<span class="text-muted fw-bold" style="font-size: 0.85rem;">➖</span>{% endif %}
        </td>
        <td><span class="badge bg-danger">{{ row.sell_rank }}</span></td>
        <td><span class="badge bg-secondary">{{ row.raw_sell_rank }}</span></td>
        
        <!-- LỢI NHUẬN -->
        <td>{{ row.target_margin }}%</td>
        <td><b class="text-primary">{{ row.actual_margin }}%</b></td>
    </tr>
    
    {% if row.boost_reason %}
    <tr class="boost-details-row" style="background-color: #fff9e6; display: none;">
        <td colspan="12" class="text-start ps-4 pb-2 pt-2 border-bottom">
            <div class="text-dark small mb-1">
                {% if row.is_boosted %}🚀 <b>Auto-Boost:</b> Đã sử dụng <b>{{ row.margin_used }}%</b> lợi nhuận dư.
                {% else %}🛡️ <b>An toàn / Tối ưu:</b> Tự động căn chỉnh gi�� theo mức Lợi nhuận chuẩn.{% endif %}
                <span class="ms-3 text-muted">|</span>
                <span class="ms-3">Lãi: <b class="text-secondary">{{ row.old_margin }}%</b> ➔ <b class="text-primary">{{ row.actual_margin }}%</b></span>
                <span class="ms-3 text-muted">|</span>
                <span class="ms-3">Top Mua: <b class="text-secondary">{{ row.orig_buy_rank }}</b> ➔ <b class="text-success">{{ row.buy_rank }}</b></span>
                <span class="ms-3 text-muted">|</span>
                <span class="ms-3">Top Bán: <b class="text-secondary">{{ row.orig_sell_rank }}</b> ➔ <b class="text-danger">{{ row.sell_rank }}</b></span>
            </div>
            <div class="text-muted small fst-italic">👉 <b>Logic:</b> {{ row.boost_reason }}</div>
        </td>
    </tr>
    {% endif %}
    {% else %}
    <tr><td colspan="12" class="text-muted py-4 text-center">Chưa có dữ liệu nào. Vui lòng đợi Cronjob chạy hoặc ấn Refresh.</td></tr>
    {% endfor %}
    """
    
    html_output = render_template_string(tbody_html, results=results)
    
    return jsonify({
        "html": html_output,
        "last_update": services.WP_CONFIG_LAST_UPDATE_STR
    })

@main_bp.route('/pending')
def pending_page():
    return render_template('pending.html')

@main_bp.route('/results')
def results_page():
    markets = [m.currency for m in Market.query.filter_by(is_active=True).all()]
    selected_currency = request.args.get('currency', markets[0] if markets else '')
    selected_side = request.args.get('side', '0')
    selected_payment = request.args.get('payment', 'all')
    page = request.args.get('page', 1, type=int)
    force_refresh = request.args.get('refresh', '0') == '1'
    
    if selected_currency and force_refresh:
        if not services.API_POOL: services.init_api_pool()
        if services.API_POOL:
            live_data = services.robust_fetch_all_multithreaded(selected_currency, selected_side)
            if live_data:
                P2PData.query.filter_by(currency=selected_currency, side=selected_side).delete()
                items = live_data.get("result", {}).get("items", [])
                records = []
                fetch_time = services.get_utc7_time_str() 
                for item in items:
                    raw_payments = item.get("payments", [])
                    mapped_payments = [PAYMENT_METHODS.get(str(p), str(p)) for p in raw_payments]
                    payments_str = ", ".join(mapped_payments) if mapped_payments else "Bank Transfer"
                    records.append(P2PData(
                        currency=selected_currency, 
                        side=selected_side, 
                        advertiser=item.get("nickName"), 
                        recent_order_num=str(item.get("recentOrderNum", "")), 
                        recent_execute_rate=str(item.get("recentExecuteRate", "")), 
                        price=str(item.get("price", "")), 
                        min_amount=str(item.get("minAmount", "")), 
                        max_amount=str(item.get("maxAmount", "")), 
                        payments=payments_str, 
                        fetch_time=fetch_time
                    ))
                db.session.bulk_save_objects(records)
                db.session.commit()

    setting = Setting.query.first()
    threshold = setting.min_max_diff if setting else 0.0
    min_usdt_limit = setting.min_usdt_limit if setting else 0.0
    max_usdt_limit = setting.max_usdt_limit if setting else 0.0
    min_execute_rate = setting.min_execute_rate if setting else 0.0
    n_val = setting.outlier_n if setting else 3.0
    pct_val = setting.outlier_percent if setting else 0.1

    def get_filtered_items(side_val):
        q = P2PData.query.filter_by(currency=selected_currency, side=side_val)
        if min_execute_rate > 0:
            q = q.filter(cast(P2PData.recent_execute_rate, Float) >= min_execute_rate)
            
        if side_val == '1':
            raw_items = q.order_by(cast(P2PData.price, Float).asc()).all()
        else:
            raw_items = q.order_by(cast(P2PData.price, Float).desc()).all()
        
        required_pays = []
        if selected_payment != 'all':
            required_pays = [p.strip() for p in selected_payment.split('|') if p.strip()]
        else:
            required_pays = next((cfg['payments_active'] for cfg in services.fetch_wp_market_config() if cfg['fiat'].upper() == selected_currency.upper()), [])

        valid_items = []
        for item in raw_items:
            if required_pays:
                item_pays = [p.strip() for p in str(item.payments).split(',')]
                has_valid_pay = False
                for rp in required_pays:
                    if rp.strip() in item_pays:
                        has_valid_pay = True
                        break
                if not has_valid_pay:
                    continue
                    
            try:
                price_val = float(str(item.price).replace(',', '').strip())
                min_a = float(str(item.min_amount).replace(',', '').strip())
                max_a = float(str(item.max_amount).replace(',', '').strip())
                
                if price_val > 0:
                    if min_usdt_limit > 0 and (min_a / price_val) > min_usdt_limit:
                        continue
                    if max_usdt_limit > 0 and (max_a / price_val) < max_usdt_limit:
                        continue
                    if threshold > 0 and ((max_a / price_val) - (min_a / price_val)) < threshold:
                        continue
            except:
                continue
                
            valid_items.append(item)
            
        return valid_items

    filtered_results_items = get_filtered_items(selected_side)
    data = FakePagination(filtered_results_items, page, 10)
    top1_is_outlier = services.is_outlier(data.items, n_val, pct_val) if data.items else False

    sell_price_str = None
    buy_price_str = None
    sell_target = None
    buy_target = None
    sell_reason = None
    buy_reason = None
    
    target_margin = 0.0
    actual_margin_str = "0.00"
    raw_sell_rank = 0
    raw_buy_rank = 0
    max_top_sell = 5
    margin_share_pct = 50.0
    
    if data.items:
        margin_record = CurrencyMargin.query.filter_by(currency=selected_currency).first()
        if margin_record:
            target_margin = margin_record.margin
            max_top_sell = margin_record.max_top_sell if margin_record.max_top_sell is not None else 5
            margin_share_pct = margin_record.margin_share_pct if margin_record.margin_share_pct is not None else 50.0
        
        raw_sell_items = get_filtered_items('1')
        raw_buy_items = get_filtered_items('0')
        
        valid_sell = []
        for i, item in enumerate(raw_sell_items):
            if i == 0 and services.is_outlier(raw_sell_items, n_val, pct_val):
                continue
            valid_sell.append(item)
            
        valid_buy = []
        for i, item in enumerate(raw_buy_items):
            if i == 0 and services.is_outlier(raw_buy_items, n_val, pct_val):
                continue
            valid_buy.append(item)
        
        sell_max_decimals = max([len(str(item.price).strip().split('.')[1].rstrip('0')) for item in valid_sell if '.' in str(item.price).strip()] + [0])
        sell_tick = 10 ** (-sell_max_decimals) if sell_max_decimals > 0 else 1
        tick_str_sell = f"{sell_tick:.{sell_max_decimals}f}" if sell_max_decimals > 0 else "1"

        buy_max_decimals = max([len(str(item.price).strip().split('.')[1].rstrip('0')) for item in valid_buy if '.' in str(item.price).strip()] + [0])
        buy_tick = 10 ** (-buy_max_decimals) if buy_max_decimals > 0 else 1
        tick_str_buy = f"{buy_tick:.{buy_max_decimals}f}" if buy_max_decimals > 0 else "1"

        N_sell = min(len(valid_sell), max_top_sell)
        opt_sell = 0
        sell_rank = 1
        sell_reason = ""
        
        if N_sell > 0:
            scenarios = [{
                'opt_sell': float(valid_sell[0].price), 
                'sell_rank': 1, 
                'reason': f"Đặt bằng giá Top 1 để tối ưu Rank Bán. (Tick size: {tick_str_sell})"
            }]
            for i in range(1, N_sell):
                test_sell = float(valid_sell[i].price) - sell_tick
                if test_sell < float(valid_sell[i-1].price):
                    test_sell = float(valid_sell[i-1].price)
                scenarios.append({
                    'opt_sell': test_sell, 
                    'sell_rank': i + 1, 
                    'reason': f"Nhét khe Top {i}-Top {i+1} để cân bằng Rank Mua/Bán. (Tick size: {tick_str_sell})"
                })
                
            m_val = target_margin / 100.0
            best_sc = None
            min_diff = float('inf')
            min_sum = float('inf')
            
            for sc in scenarios:
                t_sell = sc['opt_sell']
                t_raw_buy = t_sell * (math.sqrt(m_val**2 + 1) - m_val) if t_sell > 0 else 0
                t_buy_rank = next((j + 1 for j, b_item in enumerate(valid_buy) if t_raw_buy >= float(b_item.price)), len(valid_buy) + 1)
                
                diff = abs(sc['sell_rank'] - t_buy_rank)
                r_sum = sc['sell_rank'] + t_buy_rank
                
                if diff < min_diff or (diff == min_diff and r_sum < min_sum):
                    min_diff = diff
                    min_sum = r_sum
                    best_sc = sc
                    
            if best_sc:
                opt_sell = best_sc['opt_sell']
                sell_rank = best_sc['sell_rank']
                sell_reason = best_sc['reason']
            
        if opt_sell > 0:
            m_val = target_margin / 100.0
            raw_buy = opt_sell * (math.sqrt(m_val**2 + 1) - m_val)
            buy_rank = next((i + 1 for i, b_item in enumerate(valid_buy) if raw_buy >= float(b_item.price)), len(valid_buy) + 1)
            
            competitor_price = float(valid_buy[buy_rank - 1].price) if buy_rank <= len(valid_buy) else None
            
            if competitor_price is not None:
                opt_buy = competitor_price + buy_tick
                if opt_buy > raw_buy:
                    opt_buy = raw_buy
                buy_reason = f"Đủ đè Top {buy_rank}, ép giá dí sát người dưới ({competitor_price:g}) để tối đa Lợi nhuận. (Tick size: {tick_str_buy})"
            else:
                opt_buy = raw_buy
                buy_reason = f"Đứng cuối bảng, giữ nguyên mức giá an toàn. (Tick size: {tick_str_buy})"
                
            actual_margin = (((opt_sell**2) - (opt_buy**2)) / (2 * opt_sell * opt_buy)) * 100 if (opt_sell * opt_buy) > 0 else 0.0
            orig_buy_rank = buy_rank
            orig_sell_rank = sell_rank
            margin_before_boost = actual_margin
            margin_used = 0.0
            
            if margin_before_boost > target_margin and target_margin > 0 and margin_share_pct > 0:
                allowed_spend = (margin_before_boost - target_margin) * (margin_share_pct / 100.0)
                min_accepted_margin = margin_before_boost - allowed_spend
                buy_locked = (buy_rank <= 1)
                sell_locked = (sell_rank <= 1)
                
                while not (buy_locked and sell_locked):
                    side = 'BUY' if (not buy_locked and not sell_locked and buy_rank >= sell_rank) or (not buy_locked) else 'SELL'
                    if side == 'BUY':
                        if buy_rank - 1 < 1:
                            buy_locked = True
                            continue
                        opt_buy_test = float(valid_buy[buy_rank - 2].price) + buy_tick
                        test_margin = (((opt_sell**2) - (opt_buy_test**2)) / (2 * opt_sell * opt_buy_test)) * 100 if (opt_sell * opt_buy_test) > 0 else 0
                        if test_margin >= min_accepted_margin:
                            opt_buy = opt_buy_test
                            buy_rank -= 1
                            if buy_rank == 1:
                                buy_locked = True
                        else:
                            buy_locked = True
                    else:
                        if sell_rank - 1 < 1:
                            sell_locked = True
                            continue
                        opt_sell_test = float(valid_sell[sell_rank - 2].price) - sell_tick
                        test_margin = (((opt_sell_test**2) - (opt_buy**2)) / (2 * opt_sell_test * opt_buy)) * 100 if (opt_sell_test * opt_buy) > 0 else 0
                        if test_margin >= min_accepted_margin:
                            opt_sell = opt_sell_test
                            sell_rank -= 1
                            if sell_rank == 1:
                                sell_locked = True
                        else:
                            sell_locked = True

                actual_margin = (((opt_sell**2) - (opt_buy**2)) / (2 * opt_sell * opt_buy)) * 100 if (opt_sell * opt_buy) > 0 else 0.0
                if margin_before_boost > actual_margin:
                    margin_used = margin_before_boost - actual_margin
                    
            actual_margin_str = f"{actual_margin:.2f}"
            
            buy_target = "Top 1 (Không đối thủ)" if not valid_buy else f"Top {buy_rank}"
            if buy_rank < orig_buy_rank:
                buy_target += f" 🚀 (Leo từ Top {orig_buy_rank})"
                buy_reason += f" 👉 Dùng quỹ Lãi dư để leo Mua."
                
            sell_target = "Top 1 (Không đối thủ)" if not valid_sell else f"Top {sell_rank}"
            if sell_rank < orig_sell_rank:
                sell_target += f" 🚀 (Leo từ Top {orig_sell_rank})"
                sell_reason += f" 👉 Dùng quỹ Lãi dư để leo Bán."

            sell_price_str = f"{int(opt_sell):,}" if sell_max_decimals == 0 else f"{opt_sell:,.{sell_max_decimals}f}"
            buy_price_str = f"{int(opt_buy):,}" if buy_max_decimals == 0 else f"{opt_buy:,.{buy_max_decimals}f}"

            all_sell_data = P2PData.query.filter_by(currency=selected_currency, side='1').order_by(cast(P2PData.price, Float).asc()).all()
            raw_sell_rank = next((i + 1 for i, s in enumerate(all_sell_data) if opt_sell <= float(str(s.price).replace(',', '').strip())), len(all_sell_data) + 1)
            
            all_buy_data = P2PData.query.filter_by(currency=selected_currency, side='0').order_by(cast(P2PData.price, Float).desc()).all()
            raw_buy_rank = next((i + 1 for i, b in enumerate(all_buy_data) if opt_buy >= float(str(b.price).replace(',', '').strip())), len(all_buy_data) + 1)

        currency_configs = [cfg for cfg in services.fetch_wp_market_config() if cfg['fiat'].upper() == selected_currency.upper()]
    
        return render_template('results.html', 
                            markets=markets, 
                            data=data, 
                            sel_currency=selected_currency, 
                            sel_side=selected_side, 
                            sel_payment=selected_payment, 
                            currency_configs=currency_configs, 
                            threshold=threshold, 
                            min_usdt_limit=min_usdt_limit, 
                            max_usdt_limit=max_usdt_limit, 
                            min_execute_rate=min_execute_rate, 
                            target_margin=target_margin, 
                            actual_margin_str=actual_margin_str, 
                            sell_target=sell_target, 
                            buy_target=buy_target, 
                            sell_reason=sell_reason, 
                            buy_reason=buy_reason, 
                            sell_price_str=sell_price_str, 
                            buy_price_str=buy_price_str, 
                            top1_is_outlier=top1_is_outlier, 
                            n_val=n_val, 
                            pct_val=pct_val, 
                            raw_sell_rank=raw_sell_rank, 
                            raw_buy_rank=raw_buy_rank, 
                            setting=setting)

@main_bp.route('/all_pending')
def all_pending_page():
    pending_list = []
    old_list = []
    canceled_list = []
    tracked_buy_ids = set()
    tracked_sell_ids = set()
    
    fiat_tolerances = getattr(services, 'FIAT_TOLERANCES', {})
    CANCELLED_STATUSES = ['40', '70', '80']
    
    setting = Setting.query.first()
    blacklist = [c.strip().upper() for c in setting.blacklist_countries.split(',')] if setting and setting.blacklist_countries else []
    whitelist = [c.strip().upper() for c in setting.whitelist_countries.split(',')] if setting and setting.whitelist_countries else []
    
    def patch_usdt_for_old_data(data):
        if data and 'current_usdt' not in data:
            try:
                data['current_usdt'] = float(data.get('notifyTokenQuantity') or (float(data.get('amount', 0)) / float(data.get('price', 1))))
            except:
                data['current_usdt'] = 0.0
        return data
        
    def patch_kyc_logic(data, fiat):
        if not data: return data
        kyc = data.get('kycCountryCode', 'N/A')
        info = FIAT_COUNTRY_MAP.get(fiat)
        data['expected_codes'] = ", ".join(info['codes']) if info else "N/A"
        
        if info and kyc.upper() in info['codes']:
            data['kyc_match'] = True
        elif info and kyc not in ['N/A', 'Lỗi', '']:
            data['kyc_match'] = False
        else:
            data['kyc_match'] = None
            
        data['kyc_blacklist'] = True if data['kyc_match'] == False and kyc.upper() in blacklist else False
        data['kyc_whitelist'] = True if data['kyc_match'] == False and kyc.upper() in whitelist else False
        return data
    
    try:
        with db.engine.connect() as conn:
            rows = conn.execute(text("SELECT buy_data, sell_data, buy_pending, sell_pending FROM tracked_pairs")).fetchall()
            for r in rows:
                b_raw = json.loads(r[0]) if r[0] else None
                s_raw = json.loads(r[1]) if r[1] else None
                
                buy_data = patch_kyc_logic(patch_usdt_for_old_data(b_raw), b_raw.get('currencyId') if b_raw else '')
                sell_data = patch_kyc_logic(patch_usdt_for_old_data(s_raw), s_raw.get('currencyId') if s_raw else '')
                b_pending = r[2]
                s_pending = r[3]
                
                currency = buy_data.get('currencyId') if buy_data else (sell_data.get('currencyId') if sell_data else '')
                
                pair_kyc_scam = False
                pair_scam_reason_text = ""
                b_bl = buy_data.get('kyc_blacklist') if buy_data else False
                s_bl = sell_data.get('kyc_blacklist') if sell_data else False

                if b_bl and s_bl:
                    pair_kyc_scam = True
                    pair_scam_reason_text = "Cả 2 bên đều trong blacklist"
                elif b_bl:
                    pair_kyc_scam = True
                    pair_scam_reason_text = "Đơn Mua nằm trong blacklist"
                elif s_bl:
                    pair_kyc_scam = True
                    pair_scam_reason_text = "Đơn Bán nằm trong blacklist"

                diff = abs(float(buy_data.get('amount', 0) if buy_data else 0) - float(sell_data.get('amount', 0) if sell_data else 0))
                pair_item = {
                    'buy': buy_data, 
                    'sell': sell_data, 
                    'diff': diff, 
                    'currency': currency, 
                    'pair_kyc_scam': pair_kyc_scam, 
                    'pair_scam_reason': pair_scam_reason_text
                }
                
                if b_pending == 0 and s_pending == 0:
                    b_status = str(buy_data.get('status', '')) if buy_data else ''
                    s_status = str(sell_data.get('status', '')) if sell_data else ''
                    if b_status in CANCELLED_STATUSES or s_status in CANCELLED_STATUSES:
                        canceled_list.append(pair_item)
                    else:
                        old_list.append(pair_item)
                else: 
                    pending_list.append(pair_item)

                if buy_data: tracked_buy_ids.add(str(buy_data.get('id')))
                if sell_data: tracked_sell_ids.add(str(sell_data.get('id')))
    except Exception as e:
        print("Lỗi tải tracked_pairs:", e)

    try:
        with db.engine.connect() as conn:
            history_rows = conn.execute(text("SELECT raw_data, status FROM order_history WHERE status != '0'")).fetchall()
            for r in history_rows:
                item = json.loads(r[0])
                oid = str(item.get('id'))
                if oid in tracked_buy_ids or oid in tracked_sell_ids:
                    continue
                
                item = patch_kyc_logic(patch_usdt_for_old_data(item), item.get('currencyId', '').upper())
                pair_kyc_scam = True if item.get('kyc_blacklist') else False
                
                pair_item = {
                    'buy': item if str(item.get('side')) == '0' else None,
                    'sell': None if str(item.get('side')) == '0' else item,
                    'diff': None,
                    'currency': item.get('currencyId', '').upper(),
                    'pair_kyc_scam': pair_kyc_scam,
                    'pair_scam_reason': "Blacklist" if pair_kyc_scam else ""
                }
                
                if str(r[1]) in CANCELLED_STATUSES:
                    canceled_list.append(pair_item)
                else:
                    old_list.append(pair_item)
    except Exception as e:
        print("Lỗi tải order_history:", e)

    all_pending = []
    try:
        with db.engine.connect() as conn:
            rows = conn.execute(text("SELECT data FROM pending_cache")).fetchall()
            for row in rows:
                if row[0]:
                    all_pending.extend(json.loads(row[0]))
    except: pass

    for item in all_pending:
        if str(item.get('id')) in tracked_buy_ids or str(item.get('id')) in tracked_sell_ids:
            continue
            
        item = patch_kyc_logic(patch_usdt_for_old_data(item), item.get('currencyId', '').upper())
        pair_kyc_scam = True if item.get('kyc_blacklist') else False
        
        pending_list.append({
            'buy': item if str(item.get('side')) == '0' else None, 
            'sell': None if str(item.get('side')) == '0' else item, 
            'diff': None, 
            'currency': item.get('currencyId', '').upper(), 
            'pair_kyc_scam': pair_kyc_scam, 
            'pair_scam_reason': "Blacklist" if pair_kyc_scam else ""
        })

    def get_latest_time(data):
        times = [0]
        if data:
            for k in ['cancelTime', 'finishTime', 'createDate']:
                if data.get(k) and str(data.get(k)) != '0':
                    times.append(int(data.get(k)))
        return max(times)

    pending_list.sort(key=lambda x: -max(get_latest_time(x['buy']), get_latest_time(x['sell'])))
    old_list.sort(key=lambda x: -max(get_latest_time(x['buy']), get_latest_time(x['sell'])))
    canceled_list.sort(key=lambda x: -max(get_latest_time(x['buy']), get_latest_time(x['sell'])))

    wp_data = services.fetch_wp_market_config()
    optimal_prices = {}
    for cfg in wp_data:
        fiat = cfg['fiat'].upper()
        if fiat not in optimal_prices:
            optimal_prices[fiat] = []
            
        res = services.get_optimal_price_data(cfg['fiat'], cfg['payments_active'])
        if res:
            optimal_prices[fiat].append({
                'payments': " | ".join(cfg['payments_active']) if cfg['payments_active'] else "Tất cả", 
                'buy': res['buy_price'], 
                'sell': res['sell_price']
            })

    return render_template('all_pending.html', 
                           pending_list=pending_list, 
                           old_list=old_list, 
                           canceled_list=canceled_list, 
                           fiat_tolerances=fiat_tolerances, 
                           optimal_prices=optimal_prices)

@main_bp.route('/my_ads')
def my_ads_page():
    import time, hmac, hashlib
    
    req_groups = request.args.get('groups')
    exp = request.args.get('exp')
    sig = request.args.get('sig')

    if req_groups and exp and sig:
        if int(time.time()) > int(exp):
            return "❌ Link truy cập đã hết hạn. Vui lòng tải lại trang WordPress.", 403
            
        data_to_sign = f"{req_groups}{exp}".encode('utf-8')
        expected_sig = hmac.new(BOT_SECRET_KEY.encode('utf-8'), data_to_sign, hashlib.sha256).hexdigest()
        
        if hmac.compare_digest(expected_sig, sig):
            session['allowed_groups'] = [g.strip().lower() for g in req_groups.split(',')]
        else:
            return "❌ Chữ ký bảo mật không hợp lệ!", 403

    allowed_groups = session.get('allowed_groups', [])
    setting = Setting.query.first()
    cron_interval = setting.cron_interval if setting else 5
    
    return render_template('my_ads.html', 
                           cron_interval=cron_interval, 
                           allowed_groups_json=json.dumps(allowed_groups))