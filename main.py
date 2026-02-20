#!/usr/bin/env python3
"""
The Email Ghostwriter — 로컬 테스트 CLI

Google 로그인(OAuth)으로 Gmail에 접근하여 읽지 않은 메일을 분석하고
답장 초안을 생성합니다.

최초 실행 시 브라우저가 열리며 Google 계정으로 로그인합니다.
이후에는 저장된 토큰으로 자동 인증됩니다.

사전 준비 (개발자 1회):
  1) GCP Console → Gmail API 사용 설정
  2) OAuth 2.0 클라이언트 ID → JSON 다운로드
  3) email_ghostwriter/credentials.json 으로 저장
"""

import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent.parent / ".env")

# credentials.json / token.json 경로 (email_ghostwriter/ 폴더 내)
BASE_DIR = Path(__file__).parent
CREDENTIALS_FILE = str(BASE_DIR / "credentials.json")
TOKEN_FILE = str(BASE_DIR / "token.json")


def check_openai_key() -> bool:
    api_key = os.getenv("OPENAI_API_KEY", "")
    if not api_key or api_key.startswith("your-"):
        print("\n❌ OpenAI API 키가 설정되지 않았습니다.")
        print("   .env 파일에 OPENAI_API_KEY=sk-... 를 추가해주세요.")
        print("   🔑 발급: https://platform.openai.com/api-keys\n")
        return False
    return True


def save_report(report_data: dict, query: str) -> str:
    output_dir = Path(__file__).parent / "reports"
    output_dir.mkdir(exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    short = re.sub(r"[^\w가-힣]", "_", query[:20]) if query else "all"
    filename = f"ghostwriter_{timestamp}_{short}.json"
    filepath = output_dir / filename

    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(report_data, f, ensure_ascii=False, indent=2)

    return str(filepath)


def handle_drafts(gmail_client, report: dict) -> list[dict]:
    """사용자가 선택한 초안을 Gmail 임시보관함에 저장"""
    created = []
    replies = report.get("replies", [])

    for reply in replies:
        drafts = reply.get("drafts", [])
        if not drafts:
            continue

        print(f"\n{'─' * 50}")
        print(f"📩 원본: {reply.get('original_subject', '(제목 없음)')}")
        print(f"   보낸 사람: {reply.get('from_address', '')}")
        print(f"   요약: {reply.get('summary', '')}")
        print(f"   의도: {reply.get('intent', '')} | 긴급도: {reply.get('urgency', '')}")

        for j, draft in enumerate(drafts, 1):
            print(f"\n   [{j}] 📝 {draft.get('tone', '')} 버전")
            print(f"       제목: {draft.get('subject', '')}")
            body_lines = draft.get("body", "").split("\n")[:3]
            print(f"       미리보기: {' / '.join(l.strip() for l in body_lines if l.strip())}")
            if draft.get("key_points"):
                print(f"       핵심: {', '.join(draft['key_points'][:3])}")

        print(f"\n   [0] ⏭️  건너뛰기")

        choice = input(f"\n   👉 초안으로 저장할 버전 (0~{len(drafts)}): ").strip()

        if choice.isdigit() and 1 <= int(choice) <= len(drafts):
            selected = drafts[int(choice) - 1]
            from_addr = reply.get("from_address", "")
            email_match = re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", from_addr)
            to_addr = email_match.group() if email_match else from_addr

            result = gmail_client.create_draft(
                to=to_addr,
                subject=selected.get("subject", ""),
                body=selected.get("body", ""),
                in_reply_to=reply.get("thread_id"),
            )
            print(f"   ✅ Gmail 임시보관함에 저장 완료!")
            created.append(result)
        else:
            print("   ⏭️  건너뛰었습니다.")

    return created


def main(inputs: dict = None):
    """이메일 고스트라이터 실행.

    Args:
        inputs: API/WebSocket 모드에서 전달되는 입력 딕셔너리.
                - instruction: 검색 조건 (예: "견적 요청 메일 3개")
                - auth_code: Google OAuth authorization code (프론트에서 전달)
                None이면 CLI 모드 (로컬 테스트용).

    Returns:
        dict: API 모드에서만 결과 반환.
    """
    print("=" * 60)
    print("  📧  The Email Ghostwriter (이메일 대필 작가)")
    print("=" * 60)

    if not check_openai_key():
        if inputs is not None:
            return {"error": "OPENAI_API_KEY가 설정되지 않았습니다."}
        sys.exit(1)

    from email_ghostwriter.gmail_service import GmailClient

    # ── 1단계: Google OAuth 로그인 ──
    if inputs is not None:
        # API 모드: 플랫폼이 주입한 credentials로 인증
        # haire.yaml의 service_name: "gmail_access"
        gmail_creds = inputs.get("gmail_access")
        if not gmail_creds:
            return {"error": "'gmail_access' credentials가 주입되지 않았습니다. 플랫폼 OAuth 설정을 확인하세요."}

        print("\n🔐 플랫폼 OAuth credentials로 Gmail 연결 중...")
        try:
            gmail = GmailClient.from_tokens(
                access_token=gmail_creds["access_token"],
                refresh_token=gmail_creds.get("refresh_token", ""),
                client_id=gmail_creds.get("client_id", ""),
                client_secret=gmail_creds.get("client_secret", ""),
            )
            print(f"✅ Gmail 연결 성공! ({gmail.email_addr})")
        except Exception as e:
            return {"error": f"Gmail 연결 실패: {e}"}
    else:
        # CLI 모드: 로컬 브라우저 인증
        print("\n🔐 Google 계정으로 로그인합니다...")
        print("   (최초 실행 시 브라우저가 열립니다 → Google 로그인 → 권한 승인)")
        print("   (이후에는 자동 인증됩니다)\n")

        try:
            gmail = GmailClient.from_local_auth(
                credentials_file=CREDENTIALS_FILE,
                token_file=TOKEN_FILE,
            )
            print(f"\n✅ 로그인 성공! ({gmail.email_addr})\n")
        except FileNotFoundError as e:
            print(str(e))
            sys.exit(1)
        except Exception as e:
            print(f"\n❌ Google 로그인 실패: {e}")
            if os.path.exists(TOKEN_FILE):
                print(f"   💡 토큰 파일을 삭제하고 다시 시도해보세요:")
                print(f"      rm {TOKEN_FILE}")
            sys.exit(1)

    # ── 2단계: 사용자 입력 결정 ──
    if inputs is not None:
        user_input = inputs.get("instruction", "").strip()
    else:
        print("📌 어떤 메일의 답장을 도와드릴까요?\n")
        print("   💡 예시:")
        print('      - "견적 요청 관련 메일 3개만 가져와"')
        print('      - "미팅 제안 메일"')
        print('      - "이번 주 온 메일 5개"')
        print('      - (그냥 Enter → 읽지 않은 메일 최근 3개)\n')
        user_input = input("👉 검색 조건: ").strip()

    num_match = re.search(r"(\d+)\s*개", user_input)
    max_emails = int(num_match.group(1)) if num_match else 3
    max_emails = min(max(1, max_emails), 10)

    query = re.sub(r"\d+\s*개(만)?\s*(가져와|골라|찾아)?", "", user_input).strip()

    print(f"\n📎 검색 필터: {query or '(전체)'} | 최대 {max_emails}개")
    print("\n" + "─" * 60)
    print("🚀 메일을 분석하고 답장을 작성합니다... (약 1~3분 소요)")
    print("─" * 60 + "\n")

    # ── 3단계: 크루 실행 ──
    from email_ghostwriter.email_crew import EmailGhostwriterCrew

    crew = EmailGhostwriterCrew(
        gmail_client=gmail,
        user_query=query,
        max_emails=max_emails,
    )
    result = crew.run()

    # ── 4단계: 결과 출력 ──
    print("\n" + "=" * 60)
    print("  📊  분석 결과")
    print("=" * 60 + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))

    # API 모드: 결과 반환
    if inputs is not None:
        gmail.disconnect()
        return result

    # CLI 모드: 파일 저장 + 초안 저장
    filepath = save_report(result, query)
    print(f"\n💾 리포트 저장: {filepath}")

    replies = result.get("replies", [])
    if replies:
        print("\n" + "=" * 60)
        print("  ✉️  Gmail 초안 저장")
        print("=" * 60)
        print("  선택한 답장을 Gmail 임시보관함(Draft)에 저장합니다.")

        created = handle_drafts(gmail, result)

        if created:
            print(f"\n🎉 총 {len(created)}개의 초안이 Gmail 임시보관함에 저장되었습니다!")
            print("   → Gmail 열기 → 임시 보관함에서 확인 후 [보내기]를 누르세요.")
        else:
            print("\n📝 저장된 초안이 없습니다.")
    else:
        print("\n📭 분석할 메일이 없었습니다.")

    gmail.disconnect()
    print("\n" + "=" * 60)
    return result


if __name__ == "__main__":
    main()
