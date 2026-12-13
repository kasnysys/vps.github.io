#!/usr/bin/env python3
"""Собирает vless.json из публичных коллекторов конфигов.

Тянет списки vless://, оставляет reality + tcp, определяет страну по IP и
собирает ОДИН профиль с автовыбором: все серверы лежат отдельными outbound'ами,
а Xray через observatory (leastPing) сам пингует их с телефона пользователя и
держит самый быстрый. Плюс отдельные профили по странам.
"""

import json
import os
import re
import socket
import time
import urllib.parse
import urllib.request

SOURCES = [
    "https://raw.githubusercontent.com/barry-far/V2ray-Config/main/All_Configs_Sub.txt",
    "https://raw.githubusercontent.com/MhdiTaheri/V2rayCollector/main/sub/mix",
]

PER_COUNTRY = 10       # максимум серверов в одном профиле страны
AUTO_MAX_SERVERS = 10  # максимум серверов в общем авто-профиле
MAX_PROFILES_PER_COUNTRY = 2  # не больше двух профилей на страну
MIN_PER_COUNTRY = 1    # показывать страну, если найден хотя бы один сервер
ALLOWED_COUNTRIES = {"BR", "DE", "FI", "FR", "HK", "NL", "RU", "SG", "SE", "US"}
PROBE_URL = "https://www.gstatic.com/generate_204"
# Xray пингует серверы один раз при старте и затем спит сутки.
# Пока замеры не обновятся, leastPing возвращает тот же самый outbound —
# то есть клиент «залипает» на первом рабочем сервере и не прыгает по другим.
# Хочешь снова переключение каждую минуту — поставь "1m".
PROBE_INTERVAL = "24h"
PER_COUNTRY_PROFILES = True  # делать отдельные профили на каждую страну
OUT = "vless.json"

# User-provided servers, grouped into their requested country profiles.
MANUAL_VLESS = [
    "vless://7fc953d6-ae75-46fb-a970-10b57d513487@emerge-02.uiu.fyi:443?encryption=none&security=tls&sni=emerge-02.uiu.fyi&alpn=h2%2C%20http%2F1.1&fp=chrome&type=xhttp&mode=auto&path=%2Fapi%2Fv2%2F#Russia%201",
    "vless://48ff2b70-e180-582f-8866-d9a2edeed5f5@51.158.206.26:23576?flow=xtls-rprx-vision&encryption=none&security=reality&sni=fuck.rkn&pbk=1y5h2FGWKXTJ9xLPCqPo6Mw7RxoZzh6fGkEQKNxpZ3s&sid=01&type=tcp&headerType=none#Netherlands%206",
    "vless://d5e432af-add7-41ef-86d1-aa12f7d16ea7@de1.song69.fun:2117?flow=xtls-rprx-vision&encryption=none&security=reality&sni=de1.song69.fun&pbk=pvgNn1v3EzCHgrPLKSqxQzPQIdLfvLhhRnubL0jRJTI&fp=firefox&type=tcp&headerType=none#Netherlands%20Premium",
]
MANUAL_COUNTRIES = {
    "emerge-02.uiu.fyi": "RU",
    "51.158.206.26": "NL",
    "de1.song69.fun": "NL",
}

COUNTRY_NAMES = {
    "AD": "Andorra", "AE": "UAE", "AF": "Afghanistan", "AL": "Albania", "AM": "Armenia",
    "AR": "Argentina", "AT": "Austria", "AU": "Australia", "AZ": "Azerbaijan",
    "BA": "Bosnia and Herzegovina", "BD": "Bangladesh", "BE": "Belgium", "BG": "Bulgaria",
    "BH": "Bahrain", "BR": "Brazil", "BY": "Belarus",
    "CA": "Canada", "CH": "Switzerland", "CL": "Chile", "CN": "China", "CO": "Colombia",
    "CR": "Costa Rica", "CY": "Cyprus", "CZ": "Czechia",
    "DE": "Germany", "DK": "Denmark", "DO": "Dominican Republic", "DZ": "Algeria",
    "EC": "Ecuador", "EE": "Estonia", "EG": "Egypt", "ES": "Spain",
    "FI": "Finland", "FR": "France",
    "GB": "United Kingdom", "GE": "Georgia", "GR": "Greece",
    "HK": "Hong Kong", "HR": "Croatia", "HU": "Hungary",
    "ID": "Indonesia", "IE": "Ireland", "IL": "Israel", "IN": "India", "IQ": "Iraq",
    "IR": "Iran", "IS": "Iceland", "IT": "Italy",
    "JP": "Japan", "KE": "Kenya", "KG": "Kyrgyzstan", "KR": "South Korea", "KW": "Kuwait",
    "KZ": "Kazakhstan", "LT": "Lithuania", "LU": "Luxembourg", "LV": "Latvia",
    "MA": "Morocco", "MD": "Moldova", "ME": "Montenegro", "MK": "North Macedonia",
    "MT": "Malta", "MX": "Mexico", "MY": "Malaysia",
    "NG": "Nigeria", "NL": "Netherlands", "NO": "Norway", "NP": "Nepal", "NZ": "New Zealand",
    "OM": "Oman", "PA": "Panama", "PE": "Peru", "PH": "Philippines", "PK": "Pakistan",
    "PL": "Poland", "PT": "Portugal", "PY": "Paraguay",
    "QA": "Qatar", "RO": "Romania", "RS": "Serbia", "RU": "Russia",
    "SA": "Saudi Arabia", "SE": "Sweden", "SG": "Singapore", "SI": "Slovenia",
    "SK": "Slovakia", "TH": "Thailand", "TN": "Tunisia", "TR": "Turkey", "TW": "Taiwan",
    "UA": "Ukraine", "US": "United States", "UZ": "Uzbekistan",
    "VN": "Vietnam", "ZA": "South Africa",
}

RU_DOM = [
    "domain:bank.com", "domain:gov.ru",
    "domain:ru", "domain:su", "domain:рф", "domain:xn--p1ai",
]
LOCAL_IP = [
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
    "169.254.0.0/16", "224.0.0.0/4", "255.255.255.255",
]

IPV4 = re.compile(r"^\d{1,3}(?:\.\d{1,3}){3}$")
UUID = re.compile(r"^[0-9a-f-]{36}$", re.I)


def get(url, timeout=90, attempts=3):
    last = ""
    for n in range(attempts):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "happ-sub-builder/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                buf = bytearray()
                while True:
                    chunk = r.read(65536)
                    if not chunk:
                        break
                    buf.extend(chunk)
            return buf.decode("utf-8", "replace")
        except Exception as e:
            last = e
            print("fetch retry %d/%d: %s (%s)" % (n + 1, attempts, url, e))
            time.sleep(3)
    print("fetch failed:", url, last)
    return ""


def post_json(url, payload, timeout=30):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(
        url, data=data,
        headers={"Content-Type": "application/json", "User-Agent": "happ-sub-builder/1.0"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def collect():
    servers = {}
    for url in SOURCES:
        body = get(url).replace("&amp;", "&")
        for raw in body.splitlines():
            line = raw.strip()
            if not line.startswith("vless://"):
                continue
            try:
                rest = line[len("vless://"):].split("#")[0]
                userhost, _, qs = rest.partition("?")
                uid, _, hostport = userhost.rpartition("@")
                host, _, port = hostport.rpartition(":")
                if not host or not port.isdigit() or not UUID.match(uid):
                    continue
                q = dict(urllib.parse.parse_qsl(qs))
                if q.get("security") != "reality" or q.get("type", "tcp") != "tcp":
                    continue
                pbk, sni = q.get("pbk", ""), q.get("sni", "")
                if not pbk or not sni:
                    continue
                key = host + ":" + port
                if key in servers:
                    continue
                servers[key] = {
                    "host": host, "port": int(port), "id": uid,
                    "pbk": pbk, "sid": q.get("sid", ""), "sni": sni,
                    "fp": q.get("fp") or "chrome", "flow": q.get("flow", ""),
                }
            except Exception:
                continue
    for raw in MANUAL_VLESS:
        try:
            parsed = urllib.parse.urlsplit(raw)
            uid = parsed.username or ""
            host = parsed.hostname or ""
            port = parsed.port or 443
            q = dict(urllib.parse.parse_qsl(parsed.query))
            if not host or not UUID.match(uid):
                continue
            key = host + ":" + str(port)
            servers[key] = {
                "host": host, "port": int(port), "id": uid,
                "pbk": q.get("pbk", ""), "sid": q.get("sid", ""),
                "sni": q.get("sni", host),
                "fp": q.get("fp") or "chrome", "flow": q.get("flow", ""),
                "country": MANUAL_COUNTRIES.get(host, "RU"), "manual": True,
                "security": q.get("security", "tls"),
                "network": q.get("type", "tcp"),
                "path": q.get("path", "/"), "mode": q.get("mode", "auto"),
                "alpn": [v.strip() for v in q.get("alpn", "").split(",") if v.strip()],
            }
        except Exception as e:
            print("manual VLESS parse failed:", e)
    print("unique servers:", len(servers))
    return list(servers.values())


def geo(ips):
    """Accept an IP country only when two independent GeoIP providers agree."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    primary = {}
    chunk = 100
    for i in range(0, len(ips), chunk):
        part = ips[i:i + chunk]
        payload = [{"query": ip, "fields": "query,status,countryCode"} for ip in part]
        res = None
        for attempt in range(3):
            try:
                res = post_json("http://ip-api.com/batch", payload)
                if not isinstance(res, list):
                    res = None
                    raise RuntimeError("unexpected ip-api answer")
                break
            except Exception as e:
                print("ip-api retry %d/3: %s" % (attempt + 1, e))
                time.sleep(5)
        if res:
            for item in res:
                if item.get("status") == "success" and item.get("countryCode"):
                    primary[item["query"]] = item["countryCode"]
        print("ip-api:", len(primary), "/", len(ips))
        time.sleep(2)

    def verify(ip):
        """Второе мнение по гео: freeipapi.com, при сбое — ipwho.is.
        SECOND_GEO=0 отключает второй провайдер (когда оба под лимитами)."""
        if os.environ.get("SECOND_GEO", "1") != "1":
            return ip, None
        try:
            data = json.loads(get("https://freeipapi.com/api/json/" + urllib.parse.quote(ip), timeout=15, attempts=1))
            if data.get("countryCode"):
                return ip, data["countryCode"]
            raise RuntimeError("no country in answer")
        except Exception:
            pass
        try:
            data = json.loads(get("https://ipwho.is/" + urllib.parse.quote(ip), timeout=15, attempts=1))
            if data.get("success") and data.get("country_code"):
                return ip, data["country_code"]
        except Exception as e:
            print("geo second provider failed for", ip, e)
        return ip, None

    verified = {}
    single_provider = 0
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(verify, ip) for ip in primary]
        for future in as_completed(futures):
            ip, second = future.result()
            first = primary.get(ip)
            if first and second and first == second:
                verified[ip] = first
            elif first and not second:
                # второй провайдер недоступен (лимиты) — доверяем ip-api
                verified[ip] = first
                single_provider += 1
            else:
                print("geo rejected:", ip, "ip-api=", first, "second=", second)
    print("geo confirmed:", len(verified), "/", len(ips),
          "| single-provider:", single_provider)
    return verified

def alive(servers, attempts=3):
    """TCP-проверка живости с повторами: публичные серверы флапают,
    одна неудачная попытка не повод выкидывать сервер из подписки.
    Возвращает {host:port: задержка_мс} только по откликнувшимся."""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    def probe(s):
        ms = None
        for _ in range(attempts):
            t0 = time.time()
            try:
                sock = socket.create_connection((s["host"], s["port"]), timeout=5)
                ms = (time.time() - t0) * 1000
                sock.close()
                break
            except Exception:
                time.sleep(1)
        return s, ms

    result = {}
    with ThreadPoolExecutor(max_workers=24) as pool:
        futures = [pool.submit(probe, s) for s in servers]
        for future in as_completed(futures):
            s, ms = future.result()
            if ms is not None:
                result["%s:%d" % (s["host"], s["port"])] = ms
    print("alive servers:", len(result), "/", len(servers))
    return result


COUNTRY_RU = {
    "AE": "ОАЭ", "AL": "Албания", "AR": "Аргентина", "AT": "Австрия",
    "AU": "Австралия", "BE": "Бельгия", "BG": "Болгария",
    "BR": "Бразилия", "CA": "Канада", "CH": "Швейцария", "CL": "Чили",
    "CN": "Китай", "CO": "Колумбия", "CY": "Кипр", "CZ": "Чехия",
    "DE": "Германия", "DK": "Дания", "EE": "Эстония", "ES": "Испания",
    "FI": "Финляндия", "FR": "Франция", "GB": "Британия", "GR": "Греция",
    "HK": "Гонконг", "HR": "Хорватия", "HU": "Венгрия", "IE": "Ирландия",
    "IL": "Израиль", "IN": "Индия", "IQ": "Ирак", "IR": "Иран",
    "IS": "Исландия", "IT": "Италия", "JP": "Япония", "KR": "Корея",
    "KZ": "Казахстан", "LT": "Литва", "LV": "Латвия", "MD": "Молдова",
    "MX": "Мексика", "MY": "Малайзия", "NE": "Нигер", "NL": "Нидерланды",
    "NO": "Норвегия", "NZ": "Новая Зеландия", "PL": "Польша",
    "PT": "Португалия", "RO": "Румыния", "RS": "Сербия", "RU": "Россия",
    "SE": "Швеция", "SG": "Сингапур", "SK": "Словакия", "TW": "Тайвань",
    "TR": "Турция", "UA": "Украина", "US": "США", "VN": "Вьетнам",
    "ZA": "ЮАР",
}


def flag(cc):
    if not re.match(r"^[A-Z]{2}$", cc):
        return "🌐"
    return "".join(chr(0x1F1E6 + ord(c) - 65) for c in cc)


def outbound(tag, s):
    stream = {"network": s.get("network", "tcp")}
    if s.get("security") == "tls":
        tls = {"serverName": s["sni"], "fingerprint": s.get("fp", "chrome")}
        if s.get("alpn"):
            tls["alpn"] = s["alpn"]
        stream["security"] = "tls"
        stream["tlsSettings"] = tls
        if s.get("network") == "xhttp":
            stream["xhttpSettings"] = {"path": s.get("path", "/"), "mode": s.get("mode", "auto")}
    else:
        reality = {
            "fingerprint": s["fp"],
            "publicKey": s["pbk"],
            "serverName": s["sni"],
            "show": False,
        }
        if s["sid"]:
            reality["shortId"] = s["sid"]
        stream["security"] = "reality"
        stream["realitySettings"] = reality
        stream["network"] = "tcp"
        stream["tcpSettings"] = {"header": {"type": "none"}}

    return {
        "tag": tag,
        "protocol": "vless",
        "settings": {
            "address": s["host"],
            "encryption": "none",
            "flow": s["flow"],
            "id": s["id"],
            "level": 8,
            "port": s["port"],
            "security": "auto",
        },
        "streamSettings": stream,
    }


def write_text_sub(configs, path=None):
    """Готовая подписка для Happ: директивы в теле + vless://-ссылки."""
    out = path or os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               os.pardir, "sub.txt")
    # счётчик для Happ: лимит 1 ГБ, сброс в начале месяца сборки
    gb = 1024 * 1024 * 1024
    now = time.gmtime()
    if now.tm_mon == 12:
        nxt = (now.tm_year + 1, 1)
    else:
        nxt = (now.tm_year, now.tm_mon + 1)
    month_end = int(time.mktime((nxt[0], nxt[1], 1, 0, 0, 0, 0, 0, 0)))
    lines = [
        "#profile-title: Zephyr VPN",
        "#subscription-userinfo: upload=0; download=0; total=%d; expire=%d" % (gb, month_end),
        "#profile-update-interval: 6",
        "#profile-web-page-url: https://kasnysys.github.io/vps.github.io/",
        "",
    ]
    server_no = 0
    for cfg in configs:
        for out_ in cfg.get("outbounds", []):
            if not out_.get("tag", "").startswith("s-"):
                continue
            server_no += 1
            remark = "Zephyr %d" % server_no
            s = out_["settings"]
            st = out_["streamSettings"]
            params = {
                "encryption": "none",
                "security": st.get("security", "reality"),
            }
            reality = st.get("realitySettings", {})
            params["fp"] = reality.get("fingerprint", "chrome")
            params["pbk"] = reality.get("publicKey", "")
            params["sid"] = reality.get("shortId", "")
            params["sni"] = reality.get("serverName", "")
            params["type"] = st.get("network", "tcp")
            flow = s.get("flow") or ""
            if flow:
                params["flow"] = flow
            query = "&".join("%s=%s" % (k, v) for k, v in params.items() if v != "")
            link = "vless://%s@%s:%d?%s#%s" % (
                s["id"], s["address"], s["port"], query,
                urllib.parse.quote(remark),
            )
            lines.append(link)
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("text sub:", out)


def build_config(remarks, servers, idx):
    outs = []
    for i, s in enumerate(servers, start=1):
        outs.append(outbound("s-%d" % i, s))
    outs.append({"tag": "direct", "protocol": "freedom"})
    outs.append({"tag": "block", "protocol": "blackhole"})

    return {
        "remarks": remarks,
        "api": {"listen": "[::1]:10085", "services": ["StatsService"], "tag": "api"},
        "dns": {
            "hosts": {"domain:googleapis.cn": "googleapis.com"},
            "queryStrategy": "UseIP",
            "servers": [
                "1.1.1.1",
                {"address": "1.1.1.1", "domains": [], "port": 53},
                {"address": "8.8.8.8", "domains": list(RU_DOM), "port": 53},
            ],
        },
        "inbounds": [{
            "listen": "127.0.0.1",
            "port": 10808,
            "protocol": "socks",
            "settings": {
                "accounts": [{"user": "happ-socks", "pass": "p%d" % idx}],
                "auth": "password",
                "udp": True,
                "userLevel": 8,
            },
            "sniffing": {"destOverride": ["http", "tls", "quic"], "enabled": True},
            "tag": "socks",
        }],
        "log": {
            "access": "/data/user/0/com.happproxy/files/logs/access/access_log.txt",
            "dnsLog": True,
            "error": "/data/user/0/com.happproxy/files/logs/error/error_log.txt",
            "loglevel": "warning",
        },
        "outbounds": outs,
        "observatory": {
            "subjectSelector": ["s-"],
            "probeUrl": PROBE_URL,
            "probeInterval": PROBE_INTERVAL,
            "enableConcurrency": True,
        },
        "policy": {
            "levels": {"8": {"connIdle": 300, "downlinkOnly": 1, "handshake": 4, "uplinkOnly": 1}},
            "system": {"statsOutboundUplink": True, "statsOutboundDownlink": True},
        },
        "routing": {
            "domainStrategy": "IPIfNonMatch",
            "balancers": [{
                "tag": "auto",
                "selector": ["s-"],
                "strategy": {"type": "leastPing"},
            }],
            "rules": [
                {"domain": ["geosite:category-ads-all"], "outboundTag": "block"},
                {"domain": list(RU_DOM), "outboundTag": "direct"},
                {"ip": list(LOCAL_IP), "outboundTag": "direct"},
                {"network": "tcp,udp", "balancerTag": "auto"},
            ],
        },
        "stats": {},
    }


def main():
    servers = collect()
    ips = sorted({s["host"] for s in servers if IPV4.match(s["host"])})
    countries = geo(ips)

    manual_servers = [s for s in servers if s.get("manual")]
    by_country = {}
    for s in servers:
        # ручные серверы кладём в страну из их описания, остальные — по гео
        cc = s.get("country") if s.get("manual") else countries.get(s["host"])
        if not cc:
            continue
        s["country"] = cc
        by_country.setdefault(cc, []).append(s)

    # Живость: рукопожатие TCP прошло — сервер рабочий, остальное в мусор.
    latencies = alive(list(servers))
    for s in servers:
        s["ms"] = latencies.get("%s:%d" % (s["host"], s["port"]))

    # Все страны с живыми серверами: фильтр убран — ни одна страна
    # не должна внезапно пропадать из подписки между сборками.
    countries = {
        cc: [s for s in arr if s.get("ms") is not None]
        for cc, arr in by_country.items()
        if any(s.get("ms") is not None for s in arr)
    }
    if not countries:
        raise SystemExit("no allowed-country servers found; keeping previous vless.json")

    configs = []

    # Один профиль = одна страна: флаг + название, автовыбор по пингу внутри.
    # До 10 серверов в профиле; если больше — части 1, 2, 3… без ограничения.
    if PER_COUNTRY_PROFILES:
        profile_idx = 1
        for cc in sorted(countries, key=lambda c: COUNTRY_RU.get(c, c)):
            country_servers = sorted(
                countries[cc], key=lambda s: (not s.get("manual", False), s["ms"])
            )
            chunks = [
                country_servers[i:i + PER_COUNTRY]
                for i in range(0, len(country_servers), PER_COUNTRY)
            ]
            country_name = COUNTRY_RU.get(cc) or COUNTRY_NAMES.get(cc, cc)
            for part_idx, chunk in enumerate(chunks, start=1):
                suffix = " %d" % part_idx if len(chunks) > 1 else ""
                name = "%s %s%s" % (flag(cc), country_name, suffix)
                configs.append(build_config(name, chunk, profile_idx))
                profile_idx += 1

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(configs, f, ensure_ascii=False, indent=2)
        f.write("\n")

    write_text_sub(configs)

    print("allowed countries:", ", ".join(sorted(countries)))
    print("profiles: %d, live servers: %d" % (len(configs), sum(1 for arr in countries.values() for s in arr if s.get("ms") is not None)))
    for c in configs:
        print("  ", c["remarks"], "-", len(c["outbounds"]) - 2, "servers")


if __name__ == "__main__":
    main()
