import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from collections import Counter

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

FORBIDDEN_CARD_URL_PATTERNS = [
    r"/somangtueo/?($|\?)",
    r"/monitor/?($|\?)",
]
GENERIC_SPA_FALLBACK_TITLE = "DNA AI | 고객 전용 원고 검토"
MONITOR_API_URL = "https://growth.104-207-80-198.sslip.io/api/growth-platform?action=monitor_status"


def clean_company_name(name: str) -> str:
    return re.sub(r"^\(주\)|^㈜", "", (name or "").strip()).strip()


def extract_known_portal_map(txt: str) -> dict:
    m = re.search(r"var\s+KNOWN_PORTAL_MAP\s*=\s*\{([\s\S]*?)\};", txt)
    if not m:
        return {}
    block = m.group(1)
    pairs = re.findall(r"['\"]([^'\"]+)['\"]\s*:\s*['\"](https?://[^'\"]+)['\"]", block)
    return {k.strip(): v.strip() for k, v in pairs}


def extract_excluded_list(txt: str) -> list:
    m = re.search(r"var\s+EXCLUDED\s*=\s*\[([\s\S]*?)\];", txt)
    if not m:
        return []
    return [x.strip() for x in re.findall(r"['\"]([^'\"]+)['\"]", m.group(1))]


def extract_vip_cards(txt: str) -> list:
    # vip-hub-list 영역만 정밀 추출
    list_m = re.search(r'<div[^>]*id="vip-hub-list"[^>]*>([\s\S]*?)</div>\s*</div>\s*</div>', txt)
    scope = list_m.group(1) if list_m else txt
    tags = re.findall(r'<a\b[^>]*class="[^"]*\bvip-hub-card\b[^"]*"[^>]*>', scope)
    cards = []
    for tag in tags:
        cn_m = re.search(r'data-client-name="([^"]+)"', tag)
        hr_m = re.search(r'href="([^"]+)"', tag)
        cards.append({
            "client_name": cn_m.group(1).strip() if cn_m else "",
            "href": hr_m.group(1).strip() if hr_m else "",
        })
    return cards


def verify_live_urls(cards: list, excluded: list, errors: list) -> None:
    print("[LIVE] 1) VIP 전용관 URL 실제 HTTP 응답 및 SPA 폴백 타이틀 검증...")
    for c in cards:
        cname = c["client_name"]
        url = c["href"]
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "DNA-AI-Dashboard-Verifier/2.0"})
            with urllib.request.urlopen(req, timeout=12) as resp:
                status = resp.status
                body = resp.read(4096).decode("utf-8", errors="ignore")
            title_m = re.search(r"<title>(.*?)</title>", body, re.IGNORECASE | re.DOTALL)
            title = title_m.group(1).strip() if title_m else ""
            if status != 200:
                errors.append(f"[LIVE] {cname} 포털 비정상 HTTP 응답 ({status}): {url}")
            elif title == GENERIC_SPA_FALLBACK_TITLE:
                errors.append(
                    f"[LIVE] {cname} 포털({url})이 기본 SPA 폴백 페이지('{GENERIC_SPA_FALLBACK_TITLE}')로 응답함 — 오타/미등록 슬러그 의심"
                )
            else:
                print(f"   PASS [{status}] {cname} -> {url} (title: {title})")
        except Exception as e:
            errors.append(f"[LIVE] {cname} 포털 접속 실패 ({url}): {e}")

    print("[LIVE] 2) monitor_status API 등록 고객사 수 vs VIP 허브 카드 일치 검증...")
    try:
        req = urllib.request.Request(MONITOR_API_URL, headers={"User-Agent": "DNA-AI-Dashboard-Verifier/2.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            rows = json.loads(resp.read().decode("utf-8"))
        if not isinstance(rows, list):
            errors.append("[LIVE] monitor_status API 응답이 배열이 아닙니다.")
            return
        api_clients = [
            r["name"].strip()
            for r in rows
            if isinstance(r, dict)
            and r.get("name")
            and r["name"].strip() not in excluded
            and not re.search(r"테스트|test|sample|reviewer|demo", r["name"], re.IGNORECASE)
        ]
        card_names = [c["client_name"] for c in cards]
        api_set = set(api_clients)
        card_set = set(card_names)
        missing_in_cards = sorted(api_set - card_set)
        extra_in_cards = sorted(card_set - api_set)
        if missing_in_cards:
            errors.append(f"[LIVE] monitor_status에는 있으나 VIP 허브 카드에 누락된 고객사: {missing_in_cards}")
        if extra_in_cards:
            errors.append(f"[LIVE] VIP 허브 카드에는 있으나 monitor_status에 없는 고객사: {extra_in_cards}")
        if not missing_in_cards and not extra_in_cards:
            print(f"   PASS monitor_status ({len(api_clients)}개사) == VIP 허브 카드 ({len(card_names)}개사) 100% 일치")
    except Exception as e:
        errors.append(f"[LIVE] monitor_status API 조회 실패: {e}")


def main() -> int:
    parser = argparse.ArgumentParser(description="DNA AI 통합 대시보드 무결성 및 링크 정합성 검증 게이트")
    parser.add_argument("--live", action="store_true", help="실서버 URL(200 OK·폴백 감지) 및 monitor_status API 일치 검증 포함")
    args = parser.parse_args()

    html_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")
    with open(html_path, "r", encoding="utf-8") as f:
        txt = f.read()

    errors = []

    # 1. HTML 정상 종료 검증
    if not re.search(r"</body>\s*</html>\s*$", txt, re.IGNORECASE):
        errors.append("index.html 끝부분이 </body></html>로 정상 종료되지 않았습니다 (파일 잘림 감지).")

    # 2. 필수 DOM 요소 검증
    for required in ["btn-open-vip-hub", "vip-hub-modal", "vip-hub-list", "vip-hub-card"]:
        if required not in txt:
            errors.append(f"필수 요소 누락: {required}")

    # 3. 인라인 JS 문법 검증 (node --check)
    scripts = re.findall(r"<script(?:\s+[^>]*)?>([\s\S]*?)</script>", txt)
    if len(scripts) < 2:
        errors.append("인라인 <script> 블록이 비정상적으로 적습니다.")

    for i, s in enumerate(scripts):
        st = s.strip()
        if not st or st.startswith("{"):
            continue
        with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=False) as tf:
            tf.write(s)
            tpath = tf.name
        try:
            r = subprocess.run(["node", "--check", tpath], capture_output=True, text=True)
            if r.returncode != 0:
                errors.append(f"인라인 script #{i} 문법 오류:\n{r.stderr.strip()}")
        finally:
            if os.path.exists(tpath):
                os.unlink(tpath)

    # 4. VIP 허브 카드 중복 · 오타 URL · KNOWN_PORTAL_MAP 정합성 검증
    cards = extract_vip_cards(txt)
    if not cards:
        errors.append("VIP 허브(#vip-hub-list)에서 .vip-hub-card 요소를 찾지 못했습니다.")
    else:
        name_counts = Counter(c["client_name"] for c in cards)
        for name, cnt in name_counts.items():
            if not name:
                errors.append("VIP 허브 카드 중 data-client-name 속성이 비어있는 항목이 있습니다.")
            elif cnt > 1:
                errors.append(f"VIP 허브 중복 고객사 감지: '{name}' ({cnt}개 존재 — 1개만 허용)")

        url_counts = Counter(c["href"] for c in cards)
        for url, cnt in url_counts.items():
            if not url or not url.startswith("https://"):
                errors.append(f"VIP 허브 비정상 URL 감지: '{url}'")
            elif cnt > 1:
                errors.append(f"VIP 허브 중복 링크 URL 감지: '{url}' ({cnt}개 카드가 동일 URL 공유)")

        for c in cards:
            for pat in FORBIDDEN_CARD_URL_PATTERNS:
                if re.search(pat, c["href"], re.IGNORECASE):
                    errors.append(f"VIP 허브 금지/오타 URL 감지: {c['client_name']} -> {c['href']} (패턴: {pat})")

        # KNOWN_PORTAL_MAP vs VIP 카드 교차 일치 검증
        portal_map = extract_known_portal_map(txt)
        for c in cards:
            cname = c["client_name"]
            cleaned = clean_company_name(cname)
            mapped_url = portal_map.get(cname) or portal_map.get(cleaned)
            if mapped_url and mapped_url != c["href"]:
                errors.append(
                    f"URL 불일치 감지 ({cname}): KNOWN_PORTAL_MAP='{mapped_url}' != VIP 카드 href='{c['href']}'"
                )

        # 정적 타이틀의 'N개사 등록' 숫자와 실제 정적 카드 수 일치 검증
        title_m = re.search(r'id="vip-hub-title"[^>]*>[^<]*?(\d+)개사\s*등록', txt)
        if title_m:
            declared_cnt = int(title_m.group(1))
            if declared_cnt != len(cards):
                errors.append(
                    f"VIP 허브 등록 수 불일치: 타이틀 표기({declared_cnt}개사) != 모달 실제 카드 수({len(cards)}개)"
                )

    # 5. 전체 HTML 내 레거시 오타 슬러그(/somangtueo/) 잔존 금지
    if "/somangtueo" in txt.lower():
        errors.append("index.html 내에 폐기된 오타 경로 '/somangtueo'가 남아 있습니다.")

    # 6. 라이브 실서버 검증 (--live)
    if args.live and cards:
        excluded = extract_excluded_list(txt)
        verify_live_urls(cards, excluded, errors)

    if errors:
        print("\n[DEPLOY / COMMIT BLOCKED] web-dashboard 무결성 검증 실패:", file=sys.stderr)
        for e in errors:
            print(" - " + e, file=sys.stderr)
        return 1

    mode = "정적 + 라이브 실서버" if args.live else "정적"
    print(f"[OK] web-dashboard 무결성 검증 통과 ({mode} · VIP 카드 {len(cards)}개사 중복 0 · URL 정합성 · JS 문법 전수 PASS)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
