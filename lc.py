from datetime import datetime, timedelta, timezone
import json
import math
import os
import random
import threading
import time
from flask import Flask, jsonify
from flask_cors import CORS
import requests

app = Flask(__name__)
CORS(app)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Referer": "https://820005.com/",
}

VN_TZ = timezone(timedelta(hours=7))
POLL_INTERVAL = 3
REAL_DB_FILE = "wingo_1000_real_history.json"
MAX_REAL_RECORDS = 1000
MIN_LEARN_RECORDS = 30  # Bắt buộc học đủ tối thiểu 30 phiên thật mới bắt đầu phân tích


# ==========================================
# 1. TIỆN ÍCH THỜI GIAN & PHÂN LOẠI LỚN / NHỎ CHI TIẾT
# ==========================================
def get_ts_ms() -> int:
    return int(time.time() * 1000)


def now_str() -> str:
    return datetime.now(VN_TZ).strftime("%Y-%m-%d %H:%M:%S")


def format_time(val) -> str:
    if val is None or val == "":
        return ""
    try:
        if isinstance(val, str) and ("-" in val or ":" in val):
            return val
        num = int(val)
        sec = num / 1000.0 if num > 1e11 else float(num)
        return datetime.fromtimestamp(sec, tz=VN_TZ).strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, TypeError):
        return str(val)


def mo_ta_lon_nho_chi_tiet(size_code: str) -> str:
    if size_code == "L":
        return "LỚN (số 5, 6, 7, 8, 9 - mã L)"
    if size_code == "N":
        return "NHỎ (số 0, 1, 2, 3, 4 - mã N)"
    return "Chưa xác định"


def classify_number(num_str: str) -> dict:
    try:
        n = int(str(num_str).strip())
    except (ValueError, TypeError):
        return {
            "num": -1,
            "size": "?",
            "size_detail": "Chưa xác định",
            "size_code": "?",
            "parity": "?",
            "color": "?",
        }

    size = "LỚN" if n >= 5 else "NHỎ"
    size_code = "L" if n >= 5 else "N"
    size_detail = mo_ta_lon_nho_chi_tiet(size_code)
    parity = "CHẴN" if n % 2 == 0 else "LẺ"

    if n in (1, 3, 7, 9):
        color = "Xanh"
    elif n in (2, 4, 6, 8):
        color = "Đỏ"
    elif n == 0:
        color = "Đỏ-Tím"
    elif n == 5:
        color = "Xanh-Tím"
    else:
        color = "?"

    return {
        "num": n,
        "size": size,
        "size_detail": size_detail,
        "size_code": size_code,
        "parity": parity,
        "color": color,
    }


def fetch_json(url: str, timeout: int = 10):
    try:
        resp = requests.get(url, headers=HEADERS, timeout=timeout)
        resp.raise_for_status()
        return resp.json()
    except Exception:
        return None


def extract_history_list(payload) -> list[dict]:
    if isinstance(payload, list):
        return [x for x in payload if isinstance(x, dict)]
    if not isinstance(payload, dict):
        return []

    data_obj = payload.get("data")
    candidates = [
        data_obj.get("list") if isinstance(data_obj, dict) else None,
        payload.get("list"),
        payload.get("items"),
        data_obj if isinstance(data_obj, list) else None,
    ]
    for c in candidates:
        if isinstance(c, list):
            return [x for x in c if isinstance(x, dict)]
    return []


def parse_item(item: dict) -> dict:
    ma_phien = (
        item.get("issueNumber")
        or item.get("issue")
        or item.get("period")
        or item.get("roundId")
        or ""
    )
    ket_qua = (
        item.get("number")
        or item.get("result")
        or item.get("openCode")
        or item.get("winNumber")
        or item.get("code")
        or ""
    )
    raw_time = (
        item.get("time")
        or item.get("endTime")
        or item.get("openTime")
        or item.get("startTime")
        or item.get("createTime")
        or ""
    )
    formatted_t = format_time(raw_time) or now_str()
    info = classify_number(ket_qua)

    return {
        "ma_phien": str(ma_phien),
        "ket_qua": str(ket_qua),
        "so": info["num"],
        "lon_nho": info["size"],
        "lon_nho_chi_tiet": info["size_detail"],
        "ma_cau": info["size_code"],
        "chan_le": info["parity"],
        "mau": info["color"],
        "time": formatted_t,
    }


def fetch_current_and_latest() -> tuple[dict, list[dict]]:
    ts = get_ts_ms()
    state_url = f"https://draw.ar-lottery01.com/WinGo/WinGo_30S.json?ts={ts}"
    history_url = (
        "https://draw.ar-lottery01.com/WinGo/WinGo_30S/GetHistoryIssuePage.json"
        f"?ts={ts}"
    )

    state_raw = fetch_json(state_url)
    history_raw = fetch_json(history_url)

    current_info = {}
    if isinstance(state_raw, dict):
        cur = state_raw.get("current")
        current_info = {
            "current_issue": str(cur.get("issueNumber", "")) if isinstance(cur, dict) else "",
            "current_start": format_time(cur.get("startTime")) if isinstance(cur, dict) else "",
            "current_end": format_time(cur.get("endTime")) if isinstance(cur, dict) else "",
        }

    history_items = [parse_item(row) for row in extract_history_list(history_raw)]
    return current_info, history_items


def fetch_bootstrap_1000_real() -> list[dict]:
    collected_map: dict[str, dict] = {}
    ts = get_ts_ms()

    for page in range(1, 26):
        urls_to_try = [
            f"https://draw.ar-lottery01.com/WinGo/WinGo_30S/GetHistoryIssuePage.json?pageNo={page}&pageSize=50&ts={ts}",
            f"https://draw.ar-lottery01.com/WinGo/WinGo_30S/GetHistoryIssuePage.json?page={page}&ts={ts}",
        ]
        page_items = []
        for u in urls_to_try:
            raw = fetch_json(u, timeout=8)
            items = [parse_item(r) for r in extract_history_list(raw)]
            if items:
                page_items = items
                break

        if not page_items:
            break

        before_count = len(collected_map)
        for it in page_items:
            mp = it["ma_phien"]
            if mp and it["ma_cau"] in ("L", "N"):
                collected_map[mp] = it

        if len(collected_map) == before_count or len(collected_map) >= MAX_REAL_RECORDS:
            break
        time.sleep(0.15)

    sorted_items = sorted(collected_map.values(), key=lambda x: x["ma_phien"])
    return sorted_items[-MAX_REAL_RECORDS:]


# ==========================================
# 2. KHO 1.000 DỮ LIỆU THẬT & HỌC LIÊN TỤC
# ==========================================
class RealDataStore1000:
    def __init__(self, filepath: str = REAL_DB_FILE):
        self.filepath = filepath
        self.records: list[dict] = []
        self.seen_issues: set[str] = set()
        self.pattern_index: dict[str, dict] = {}
        self.total_learned_steps = 0
        self.load_and_sync_api()

    def is_ready_to_predict(self) -> bool:
        """Kiểm tra đã học đủ tối thiểu 30 phiên thật hay chưa"""
        return len(self.records) >= MIN_LEARN_RECORDS

    def load_and_sync_api(self):
        if os.path.exists(self.filepath):
            try:
                with open(self.filepath, "r", encoding="utf-8") as f:
                    saved = json.load(f)
                if isinstance(saved, list):
                    for r in saved:
                        mp = r.get("ma_phien", "")
                        if mp and mp not in self.seen_issues and r.get("ma_cau") in ("L", "N"):
                            self.seen_issues.add(mp)
                            self.records.append(r)
            except Exception:
                pass

        api_items = fetch_bootstrap_1000_real()
        for r in api_items:
            mp = r["ma_phien"]
            if mp and mp not in self.seen_issues:
                self.seen_issues.add(mp)
                self.records.append(r)

        self.records.sort(key=lambda x: x["ma_phien"])
        if len(self.records) > MAX_REAL_RECORDS:
            self.records = self.records[-MAX_REAL_RECORDS:]
            self.seen_issues = {r["ma_phien"] for r in self.records}

        self.rebuild_real_patterns()
        self.save()

    def learn_incremental(self):
        seq = [r["ma_cau"] for r in self.records if r["ma_cau"] in ("L", "N")]
        n = len(seq)
        if n < 4:
            return
        nxt = seq[-1]
        for length in range(3, min(11, n)):
            pat = "".join(seq[-1 - length : -1])
            if pat not in self.pattern_index:
                self.pattern_index[pat] = {"L": 0, "N": 0}
            self.pattern_index[pat][nxt] += 1
        self.total_learned_steps += 1

    def add_new_real_records(self, items: list[dict]) -> list[dict]:
        new_added = []
        for r in reversed(items):
            mp = r["ma_phien"]
            if not mp or mp in self.seen_issues or r.get("ma_cau") not in ("L", "N"):
                continue
            self.seen_issues.add(mp)
            self.records.append(r)
            new_added.append(r)
            self.learn_incremental()

        if new_added:
            if len(self.records) > MAX_REAL_RECORDS:
                self.records = self.records[-MAX_REAL_RECORDS:]
                self.seen_issues = {r["ma_phien"] for r in self.records}
                self.rebuild_real_patterns()
            self.save()

        return new_added

    def rebuild_real_patterns(self):
        self.pattern_index.clear()
        seq = [r["ma_cau"] for r in self.records if r["ma_cau"] in ("L", "N")]
        n = len(seq)
        for i in range(3, n):
            nxt = seq[i]
            for length in range(3, min(11, i + 1)):
                pat = "".join(seq[i - length : i])
                if pat not in self.pattern_index:
                    self.pattern_index[pat] = {"L": 0, "N": 0}
                self.pattern_index[pat][nxt] += 1

    def query_real_pattern(self, seq: list[str]) -> dict:
        if len(seq) < 3:
            return {"du_doan": "L", "prob_L": 0.5, "matched_len": 0, "pattern": "", "L": 0, "N": 0}

        for length in range(min(10, len(seq)), 2, -1):
            pat = "".join(seq[-length:])
            stat = self.pattern_index.get(pat)
            if stat and (stat["L"] + stat["N"]) >= 2:
                total = stat["L"] + stat["N"]
                prob_L = stat["L"] / total
                pred = "L" if prob_L >= 0.5 else "N"
                return {
                    "du_doan": pred,
                    "prob_L": round(prob_L, 3),
                    "matched_len": length,
                    "pattern": pat,
                    "L": stat["L"],
                    "N": stat["N"],
                }

        return {"du_doan": "L", "prob_L": 0.5, "matched_len": 0, "pattern": "", "L": 0, "N": 0}

    def save(self):
        try:
            with open(self.filepath, "w", encoding="utf-8") as f:
                json.dump(self.records, f, ensure_ascii=False, indent=2)
        except Exception:
            pass


# ==========================================
# 3. PHÂN BIỆT CẦU CHỐNG LOẠN CẦU & THỐNG KÊ 1-8 PHIÊN
# ==========================================
def calc_shannon_entropy(sub_seq: list[str]) -> float:
    n = len(sub_seq)
    if n == 0:
        return 1.0
    p_L = sub_seq.count("L") / n
    p_N = 1.0 - p_L
    if p_L == 0 or p_N == 0:
        return 0.0
    return -(p_L * math.log2(p_L) + p_N * math.log2(p_N))


class AntiChaosPatternAnalyzer:
    def __init__(self):
        self.locked_family = "CHUA_CO"
        self.lock_age = 0

    def analyze(self, records: list[dict]) -> dict:
        seq = [r["ma_cau"] for r in records if r["ma_cau"] in ("L", "N")]
        if not seq:
            return {
                "nhom_cau": "CHƯA CÓ",
                "ten_cau": "Chưa có dữ liệu",
                "dang_cau": "Chưa xác định",
                "nhip_cau": "-",
                "trang_thai_cau": "Khởi tạo",
                "entropy": 1.0,
                "du_doan": "L",
                "conf": 0.5,
                "chuoi_15": "",
                "mo_ta": "",
            }

        window = seq[-16:]
        entropy_12 = calc_shannon_entropy(seq[-12:])

        runs = []
        for ch in window:
            if not runs or runs[-1][0] != ch:
                runs.append([ch, 1])
            else:
                runs[-1][1] += 1

        recent_runs = runs[-6:]
        nhip_cau = "-".join(f"{r[0]}{r[1]}" for r in recent_runs)
        nhip_so = [r[1] for r in recent_runs]
        streak_char = window[-1]
        streak_len = runs[-1][1]

        detected_family = "CAU_NHIEU"
        ten_cau = "Cầu Nhiễu / Biến Động Tự Do"
        dang_cau = "Cầu Loạn"
        du_doan = "N" if streak_char == "L" else "L"
        conf = 0.52
        mo_ta = "Không khớp mẫu cầu chuẩn, ưu tiên hồi quy"

        if streak_len >= 3:
            detected_family = "CAU_BET"
            if streak_len <= 5:
                ten_cau = f"Cầu Bệt {streak_char} (Tay {streak_len})"
                dang_cau = "Cầu Bệt Thuận"
                du_doan = streak_char
                conf = 0.74
                mo_ta = f"Đang bệt {streak_len} tay {streak_char} -> Theo bệt"
            else:
                ten_cau = f"Cầu Bệt Dài {streak_char} (Tay {streak_len})"
                dang_cau = "Cầu Bệt Dài"
                du_doan = "N" if streak_char == "L" else "L"
                conf = 0.68
                mo_ta = f"Bệt đã {streak_len} tay -> Canh bẻ sang {du_doan}"

        elif len(nhip_so) >= 4 and all(x == 1 for x in nhip_so[-4:]):
            detected_family = "CAU_1_1"
            alt_cnt = sum(1 for r in reversed(runs) if r[1] == 1)
            du_doan = "N" if streak_char == "L" else "L"
            ten_cau = f"Cầu 1-1 ({alt_cnt} nhịp đảo)"
            dang_cau = "Cầu 1-1"
            conf = 0.75
            mo_ta = f"Đảo L-N đều -> Bắt đảo {du_doan}"

        elif len(nhip_so) >= 3 and nhip_so[-2] == 2 and nhip_so[-3] == 2:
            detected_family = "CAU_2_2"
            if nhip_so[-1] == 1:
                ten_cau = "Cầu 2-2 (Lên tay 2)"
                dang_cau = "Cầu 2-2 Thuận"
                du_doan = streak_char
                conf = 0.76
                mo_ta = f"Đủ khung 2-2 -> Bắt tiếp {streak_char}"
            elif nhip_so[-1] == 2:
                du_doan = "N" if streak_char == "L" else "L"
                ten_cau = "Cầu 2-2 (Tròn cặp -> Đảo)"
                dang_cau = "Cầu 2-2 Đảo"
                conf = 0.73
                mo_ta = f"Hết cặp 2 -> Đảo sang {du_doan}"

        elif len(nhip_so) >= 2 and nhip_so[-2] in (3, 4):
            t_len = nhip_so[-2]
            detected_family = f"CAU_{t_len}_{t_len}"
            if nhip_so[-1] < t_len:
                ten_cau = f"Cầu {t_len}-{t_len} (Tay {nhip_so[-1]}/{t_len})"
                dang_cau = f"Cầu {t_len}-{t_len} Thuận"
                du_doan = streak_char
                conf = 0.71
                mo_ta = f"Theo khối {t_len} -> Bắt {streak_char}"
            elif nhip_so[-1] == t_len:
                du_doan = "N" if streak_char == "L" else "L"
                ten_cau = f"Cầu {t_len}-{t_len} (Đủ khối -> Đảo)"
                dang_cau = f"Cầu {t_len}-{t_len} Đảo"
                conf = 0.69
                mo_ta = f"Đủ {t_len} tay -> Đảo sang {du_doan}"

        elif len(nhip_so) >= 3 and tuple(nhip_so[-3:]) in {
            (2, 1, 2), (1, 2, 1), (3, 1, 3), (1, 3, 1), (4, 1, 4), (1, 4, 1)
        }:
            last3 = tuple(nhip_so[-3:])
            detected_family = "CAU_LECH_NHIP"
            du_doan = "N" if streak_char == "L" else "L"
            ten_cau = f"Cầu Lệch Nhịp {'-'.join(map(str, last3))}"
            dang_cau = f"Cầu Nhịp {'-'.join(map(str, last3))}"
            conf = 0.71
            mo_ta = f"Khớp nhịp {last3} -> Đảo sang {du_doan}"

        elif len(window) >= 4 and window[-1] == window[-4] and window[-2] == window[-3] and window[-1] != window[-2]:
            detected_family = "CAU_DOI_XUNG"
            du_doan = "N" if streak_char == "L" else "L"
            ten_cau = "Cầu Đối Xứng (A-B-B-A)"
            dang_cau = "Cầu Đối Xứng"
            conf = 0.67
            mo_ta = f"Mẫu gương {''.join(window[-4:])} -> Bắt {du_doan}"

        if detected_family == "CAU_NHIEU":
            if entropy_12 >= 0.96:
                trang_thai = "VÙNG NHIỄU CAO (Chống loạn: Giảm trọng số cầu, ưu tiên hồi quy)"
                conf = 0.51
            else:
                trang_thai = "CHUYỂN TIẾP CẦU (Đang dò nhịp mới)"
        else:
            if detected_family == self.locked_family:
                self.lock_age += 1
                trang_thai = f"ĐANG KHÓA CẦU ({detected_family} - ổn định {self.lock_age} phiên)"
                conf = min(0.80, conf + 0.02)
            else:
                self.locked_family = detected_family
                self.lock_age = 1
                trang_thai = f"XÁC NHẬN CẦU MỚI ({detected_family})"

        return {
            "nhom_cau": detected_family,
            "ten_cau": ten_cau,
            "dang_cau": dang_cau,
            "nhip_cau": nhip_cau,
            "trang_thai_cau": trang_thai,
            "entropy": round(entropy_12, 3),
            "du_doan": du_doan,
            "conf": round(conf, 3),
            "chuoi_15": "".join(seq[-15:]),
            "mo_ta": mo_ta,
        }


def analyze_windows_1_to_8(records: list[dict]) -> list[dict]:
    seq = [r["ma_cau"] for r in records if r["ma_cau"] in ("L", "N")]
    results = []
    if not seq:
        return results

    for k in range(1, 9):
        sub = seq[-k:]
        actual_k = len(sub)
        c_L = sub.count("L")
        c_N = sub.count("N")
        pct_L = round(c_L / actual_k * 100, 1)

        w_L = sum(1.2 ** idx for idx, ch in enumerate(sub) if ch == "L")
        w_N = sum(1.2 ** idx for idx, ch in enumerate(sub) if ch == "N")
        w_prob_L = round(w_L / (w_L + w_N), 3)

        runs = []
        for ch in sub:
            if not runs or runs[-1][0] != ch:
                runs.append([ch, 1])
            else:
                runs[-1][1] += 1
        nhip_str = "-".join(str(r[1]) for r in runs)

        if actual_k == 1:
            trend = f"Vừa ra {sub[-1]}"
            pred_k = sub[-1]
        elif c_L == actual_k:
            trend = f"Bệt L ({actual_k} tay)"
            pred_k = "L" if actual_k <= 5 else "N"
        elif c_N == actual_k:
            trend = f"Bệt N ({actual_k} tay)"
            pred_k = "N" if actual_k <= 5 else "L"
        elif all(r[1] == 1 for r in runs) and actual_k >= 3:
            trend = "Đảo 1-1 liên tục"
            pred_k = "N" if sub[-1] == "L" else "L"
        elif pct_L >= 75:
            trend = f"Lệch L ({pct_L}%) -> Canh N"
            pred_k = "N"
        elif pct_L <= 25:
            trend = f"Lệch N ({100 - pct_L:.1f}%) -> Canh L"
            pred_k = "L"
        else:
            trend = "Giằng co cân bằng"
            pred_k = "L" if w_prob_L >= 0.5 else "N"

        results.append({
            "so_phien": k,
            "chuoi": "".join(sub),
            "L": c_L,
            "N": c_N,
            "pct_L": pct_L,
            "w_prob_L": w_prob_L,
            "nhip": nhip_str,
            "xu_huong": trend,
            "du_doan": pred_k,
        })
    return results


# ==========================================
# 4. HỆ THỐNG DỰ ĐOÁN HỌC LIÊN TỤC & TỰ CÂN CHỈNH
# ==========================================
class AdaptiveRealPredictor:
    def __init__(self, store: RealDataStore1000):
        self.store = store
        self.cau_analyzer = AntiChaosPatternAnalyzer()
        self.algo_weights = {
            "real_kb": 0.25,
            "cau": 0.25,
            "weight": 0.20,
            "model": 0.20,
            "random": 0.10,
        }
        self.last_algo_votes: dict[str, str] = {}
        self.weights_ml = [0.0] * 5
        self.bias_ml = 0.0
        self.lr = 0.05
        self._initial_train_ml()

    def _initial_train_ml(self):
        seq = [r["ma_cau"] for r in self.store.records if r["ma_cau"] in ("L", "N")]
        if len(seq) < MIN_LEARN_RECORDS:
            return
        vals = [1.0 if x == "L" else -1.0 for x in seq[-400:]]
        for _ in range(5):
            for i in range(5, len(vals)):
                x = vals[i - 5 : i]
                y = 1.0 if vals[i] > 0 else 0.0
                z = sum(w * xi for w, xi in zip(self.weights_ml, x)) + self.bias_ml
                pred = 1.0 / (1.0 + math.exp(-max(-10, min(10, z))))
                err = y - pred
                for j in range(5):
                    self.weights_ml[j] += self.lr * err * x[j]
                self.bias_ml += self.lr * err

    def update_online_after_result(self, actual_code: str):
        if self.last_algo_votes and actual_code in ("L", "N"):
            for k, vote in self.last_algo_votes.items():
                if vote == actual_code:
                    self.algo_weights[k] = min(0.45, self.algo_weights[k] * 1.06)
                else:
                    self.algo_weights[k] = max(0.05, self.algo_weights[k] * 0.94)
            s = sum(self.algo_weights.values())
            if s > 0:
                for k in self.algo_weights:
                    self.algo_weights[k] = round(self.algo_weights[k] / s, 4)

        seq = [r["ma_cau"] for r in self.store.records if r["ma_cau"] in ("L", "N")]
        if len(seq) >= MIN_LEARN_RECORDS:
            x = [1.0 if ch == "L" else -1.0 for ch in seq[-6:-1]]
            y = 1.0 if seq[-1] == "L" else 0.0
            z = sum(w * xi for w, xi in zip(self.weights_ml, x)) + self.bias_ml
            pred = 1.0 / (1.0 + math.exp(-max(-10, min(10, z))))
            err = y - pred
            for j in range(5):
                self.weights_ml[j] += self.lr * err * x[j]
            self.bias_ml += self.lr * err

    def calc_multi_window_weights(self, seq: list[str], win_1_8: list[dict]) -> dict:
        if not seq:
            return {"du_doan": "L", "prob_L": 0.5, "chi_tiet": "Chưa có dữ liệu"}

        frame_weights = {1: 0.05, 2: 0.08, 3: 0.15, 4: 0.17, 5: 0.15, 6: 0.12, 7: 0.13, 8: 0.15}
        score_L = 0.0
        total_w = 0.0
        for item in win_1_8:
            fw = frame_weights.get(item["so_phien"], 0.1)
            score_L += item["w_prob_L"] * fw
            total_w += fw

        prob_L_1_8 = score_L / total_w if total_w > 0 else 0.5

        w20 = seq[-20:]
        ratio_20_L = w20.count("L") / len(w20)
        if ratio_20_L > 0.65:
            final_w_L = 0.4 * prob_L_1_8 + 0.6 * (1.0 - ratio_20_L)
            note = f"1-8P={prob_L_1_8:.2f} | 20P lệch L ({ratio_20_L*100:.0f}%) -> Bù N"
        elif ratio_20_L < 0.35:
            final_w_L = 0.4 * prob_L_1_8 + 0.6 * (1.0 - ratio_20_L)
            note = f"1-8P={prob_L_1_8:.2f} | 20P lệch N ({(1-ratio_20_L)*100:.0f}%) -> Bù L"
        else:
            final_w_L = prob_L_1_8
            note = f"Trọng số 1-8P={prob_L_1_8:.2f} | 20P cân bằng ({ratio_20_L*100:.0f}% L)"

        pred = "L" if final_w_L >= 0.5 else "N"
        return {"du_doan": pred, "prob_L": round(final_w_L, 3), "chi_tiet": note}

    def calc_model(self, seq: list[str]) -> dict:
        if len(seq) < MIN_LEARN_RECORDS:
            return {"du_doan": "L", "prob_L": 0.5, "chi_tiet": f"Đang học đủ {MIN_LEARN_RECORDS} phiên"}

        state3 = "".join(seq[-3:])
        c_L, c_N = 1, 1
        for i in range(len(seq) - 3):
            if "".join(seq[i : i + 3]) == state3:
                if seq[i + 3] == "L":
                    c_L += 1
                else:
                    c_N += 1
        mk3_L = c_L / (c_L + c_N)

        x_last = [1.0 if ch == "L" else -1.0 for ch in seq[-5:]]
        z = sum(w * xi for w, xi in zip(self.weights_ml, x_last)) + self.bias_ml
        ml_L = 1.0 / (1.0 + math.exp(-max(-10, min(10, z))))

        prob_L = 0.55 * mk3_L + 0.45 * ml_L
        pred = "L" if prob_L >= 0.5 else "N"
        return {
            "du_doan": pred,
            "prob_L": round(prob_L, 3),
            "chi_tiet": f"Markov3({state3})={mk3_L:.2f} | OnlineML={ml_L:.2f}",
        }

    def calc_random(self, base_prob_L: float) -> dict:
        noise = random.uniform(-0.10, 0.10)
        st_L = max(0.05, min(0.95, base_prob_L + noise))
        roll = random.random()
        pred = "L" if roll < st_L else "N"
        return {
            "du_doan": pred,
            "prob_L": round(st_L, 3),
            "chi_tiet": f"Roll={roll:.2f} vs Ngưỡng={st_L:.2f}",
        }

    def predict(self) -> dict:
        records = self.store.records
        seq = [r["ma_cau"] for r in records if r["ma_cau"] in ("L", "N")]

        win_1_8 = analyze_windows_1_to_8(records)
        cau_info = self.cau_analyzer.analyze(records)
        prob_L_cau = cau_info["conf"] if cau_info["du_doan"] == "L" else (1.0 - cau_info["conf"])

        real_kb_info = self.store.query_real_pattern(seq)
        prob_L_kb = real_kb_info["prob_L"]

        weight_info = self.calc_multi_window_weights(seq, win_1_8)
        model_info = self.calc_model(seq)

        base_avg = (prob_L_kb + prob_L_cau + weight_info["prob_L"] + model_info["prob_L"]) / 4.0
        rand_info = self.calc_random(base_avg)

        w_cau_eff = self.algo_weights["cau"] * (0.5 if cau_info["nhom_cau"] == "CAU_NHIEU" else 1.0)
        w_other_scale = (1.0 - w_cau_eff) / max(1e-6, (1.0 - self.algo_weights["cau"]))

        final_prob_L = (
            (self.algo_weights["real_kb"] * w_other_scale) * prob_L_kb
            + w_cau_eff * prob_L_cau
            + (self.algo_weights["weight"] * w_other_scale) * weight_info["prob_L"]
            + (self.algo_weights["model"] * w_other_scale) * model_info["prob_L"]
            + (self.algo_weights["random"] * w_other_scale) * rand_info["prob_L"]
        )

        self.last_algo_votes = {
            "real_kb": real_kb_info["du_doan"],
            "cau": cau_info["du_doan"],
            "weight": weight_info["du_doan"],
            "model": model_info["du_doan"],
            "random": rand_info["du_doan"],
        }

        chot = "LỚN" if final_prob_L >= 0.5 else "NHỎ"
        ma_chot = "L" if chot == "LỚN" else "N"
        chot_chi_tiet = mo_ta_lon_nho_chi_tiet(ma_chot)
        conf = final_prob_L if final_prob_L >= 0.5 else (1.0 - final_prob_L)

        return {
            "chot_cuoi": chot,
            "chot_chi_tiet": chot_chi_tiet,
            "ma_chot": ma_chot,
            "tin_cay": round(conf * 100, 1),
            "prob_L": round(final_prob_L * 100, 1),
            "prob_N": round((1.0 - final_prob_L) * 100, 1),
            "win_1_8": win_1_8,
            "real_kb": real_kb_info,
            "cau_info": cau_info,
            "weight_info": weight_info,
            "model_info": model_info,
            "rand_info": rand_info,
            "algo_weights": dict(self.algo_weights),
        }


# ==========================================
# 5. TRẠNG THÁI SHARED & VÒNG LẶP CHẠY NỀN 24/7
# ==========================================
store = RealDataStore1000(REAL_DB_FILE)
predictor = AdaptiveRealPredictor(store)

STATE_LOCK = threading.Lock()
LIVE_STATE = {
    "trang_thai_hoc": f"{len(store.records)}/{MIN_LEARN_RECORDS} phiên thật",
    "phien_ke_tiep": {},
    "ket_qua_gan_nhat": {},
    "thong_ke_thang_thua": {
        "tong_thang": 0,
        "tong_thua": 0,
    },
    "thong_bao_tach_roi": {
        "thong_bao_1_ket_qua": "",
        "thong_bao_2_thang_thua": "Tổng thắng: 0 | Tổng thua: 0",
        "thong_bao_3_phien_ke_tiep": f"Đang học dữ liệu thật: {len(store.records)}/{MIN_LEARN_RECORDS} phiên (Chưa mở phân tích)",
    },
}


def background_worker():
    last_current_issue = None
    last_prediction = None
    win_count = 0
    lose_count = 0
    ml_bootstrapped = store.is_ready_to_predict()

    while True:
        try:
            current_info, latest_items = fetch_current_and_latest()
            cur_issue = current_info.get("current_issue", "")
            new_real_rows = store.add_new_real_records(latest_items)
            total_real = len(store.records)

            # Ngay khi vừa đạt đủ 30 phiên thật -> Khởi huấn luyện Model ML
            if not ml_bootstrapped and store.is_ready_to_predict():
                predictor._initial_train_ml()
                ml_bootstrapped = True

            for row in new_real_rows:
                actual_code = row["ma_cau"]
                if store.is_ready_to_predict():
                    predictor.update_online_after_result(actual_code)

                tb1 = f"Phiên {row['ma_phien']}: {row['ket_qua']} -> {row['lon_nho_chi_tiet']}"

                with STATE_LOCK:
                    tb2 = LIVE_STATE["thong_bao_tach_roi"]["thong_bao_2_thang_thua"]

                if last_prediction and last_prediction["issue"] == row["ma_phien"]:
                    pred_code = last_prediction["code"]
                    if actual_code == pred_code:
                        win_count += 1
                    else:
                        lose_count += 1

                    tb2 = f"Tổng thắng: {win_count} | Tổng thua: {lose_count}"

                    with STATE_LOCK:
                        LIVE_STATE["thong_ke_thang_thua"] = {
                            "tong_thang": win_count,
                            "tong_thua": lose_count,
                        }

                with STATE_LOCK:
                    LIVE_STATE["trang_thai_hoc"] = f"{total_real}/{MIN_LEARN_RECORDS} phiên thật"
                    LIVE_STATE["ket_qua_gan_nhat"] = row
                    LIVE_STATE["thong_bao_tach_roi"]["thong_bao_1_ket_qua"] = tb1
                    LIVE_STATE["thong_bao_tach_roi"]["thong_bao_2_thang_thua"] = tb2

            if cur_issue and cur_issue != last_current_issue:
                last_current_issue = cur_issue

                # Nếu CHƯA đủ 30 phiên thật -> Chỉ học tiếp, chưa phân tích/dự đoán
                if not store.is_ready_to_predict():
                    wait_msg = (
                        f"Phiên kế tiếp: {cur_issue}\n"
                        f"Trạng thái: Đang học dữ liệu thật ({total_real}/{MIN_LEARN_RECORDS} phiên) - Đủ 30 phiên sẽ bắt đầu phân tích"
                    )
                    with STATE_LOCK:
                        LIVE_STATE["trang_thai_hoc"] = f"{total_real}/{MIN_LEARN_RECORDS} phiên thật"
                        LIVE_STATE["phien_ke_tiep"] = {
                            "ma_phien": cur_issue,
                            "trang_thai": "DANG_HOC_DU_LIEU",
                            "da_hoc": f"{total_real}/{MIN_LEARN_RECORDS}",
                        }
                        LIVE_STATE["thong_bao_tach_roi"]["thong_bao_3_phien_ke_tiep"] = wait_msg
                    last_prediction = None
                else:
                    # ĐÃ ĐỦ >= 30 PHIÊN THẬT -> Phân tích & chốt LỚN / NHỎ
                    pred = predictor.predict()
                    cau = pred["cau_info"]

                    tb3 = (
                        f"Phiên kế tiếp: {cur_issue}\n"
                        f"Dự đoán: {pred['chot_chi_tiet']}\n"
                        f"Tỉ lệ: {pred['tin_cay']}%\n"
                        f"Dạng cầu: {cau['dang_cau']}"
                    )

                    with STATE_LOCK:
                        LIVE_STATE["trang_thai_hoc"] = f"{total_real}/{MAX_REAL_RECORDS} phiên thật (Sẵn sàng)"
                        LIVE_STATE["phien_ke_tiep"] = {
                            "ma_phien": cur_issue,
                            "bat_dau": current_info.get("current_start", ""),
                            "ket_thuc_du_kien": current_info.get("current_end", ""),
                            "du_doan": pred["chot_cuoi"],
                            "du_doan_chi_tiet": pred["chot_chi_tiet"],
                            "ti_le": f"{pred['tin_cay']}%",
                            "ti_le_chi_tiet": {
                                "lon_5_9": f"{pred['prob_L']}%",
                                "nho_0_4": f"{pred['prob_N']}%",
                            },
                            "dang_cau": cau["dang_cau"],
                            "loai_cau": {
                                "ten_cau": cau["ten_cau"],
                                "dang_cau": cau["dang_cau"],
                                "nhip_cau": cau["nhip_cau"],
                                "bo_loc_chong_loan": cau["trang_thai_cau"],
                                "entropy": cau["entropy"],
                                "chuoi_15_phien": cau["chuoi_15"],
                            },
                            "thong_ke_1_den_8_phien": pred["win_1_8"],
                            "chi_tiet_thuat_toan": {
                                "kho_1000_that": pred["real_kb"],
                                "phan_biet_cau": cau,
                                "trong_so_1_8p": pred["weight_info"],
                                "model_online": pred["model_info"],
                                "random": pred["rand_info"],
                                "trong_so_thich_nghi": pred["algo_weights"],
                            },
                            "du_lieu_hoc_that": f"{total_real}/{MAX_REAL_RECORDS}",
                        }
                        LIVE_STATE["thong_bao_tach_roi"]["thong_bao_3_phien_ke_tiep"] = tb3

                    last_prediction = {
                        "issue": cur_issue,
                        "code": pred["ma_chot"],
                    }
        except Exception:
            pass

        time.sleep(POLL_INTERVAL)


# Khởi chạy luồng nền ngay khi ứng dụng khởi động
threading.Thread(target=background_worker, daemon=True).start()


# ==========================================
# 6. CÁC ENDPOINT API TRẢ VỀ LINK JSON
# ==========================================
@app.route("/", methods=["GET"])
@app.route("/api/predict", methods=["GET"])
def api_predict():
    with STATE_LOCK:
        return jsonify({
            "status": "online",
            "cap_nhat_luc": now_str(),
            "trang_thai_hoc": LIVE_STATE["trang_thai_hoc"],
            "phien_ke_tiep": LIVE_STATE["phien_ke_tiep"],
            "thong_ke_thang_thua": LIVE_STATE["thong_ke_thang_thua"],
            "ket_qua_gan_nhat": LIVE_STATE["ket_qua_gan_nhat"],
            "thong_bao_tach_roi": LIVE_STATE["thong_bao_tach_roi"],
        })


@app.route("/api/history", methods=["GET"])
def api_history():
    return jsonify({
        "tong_so_phien_that": len(store.records),
        "toi_thieu_de_phan_tich": MIN_LEARN_RECORDS,
        "du_lieu_30_phien_gan_nhat": store.records[-30:],
    })


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)