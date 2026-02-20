"""Gmail OAuth 연동 모듈 — Google 로그인 원클릭 지원

사용자는 "Google로 로그인" 버튼만 누르면 됩니다.
GCP OAuth 설정은 개발자가 1회만 하면 됩니다.

두 가지 모드:
  1. 웹 모드  — 프론트엔드에서 받은 auth code / 토큰으로 바로 연동
  2. 로컬 모드 — 브라우저 기반 OAuth 인증으로 테스트

웹 연동 예시 (Flask/FastAPI 등):
    >>> # 프론트엔드 Google 로그인 팝업 → auth_code 전달
    >>> client = GmailClient.from_auth_code(
    ...     auth_code=request.json["code"],
    ...     client_id=os.environ["GOOGLE_CLIENT_ID"],
    ...     client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
    ... )
    >>> emails = client.fetch_unread_emails(query="견적", max_results=3)

로컬 테스트 예시:
    >>> client = GmailClient.from_local_auth("credentials.json")
"""

import base64
import os
from email.mime.text import MIMEText

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow, InstalledAppFlow
from googleapiclient.discovery import build

# Gmail API 권한 — 읽기 + 초안 작성만 (최소 권한)
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
]


class GmailClient:
    """Gmail API 클라이언트 — OAuth 2.0 기반

    사용자 비밀번호를 절대 다루지 않습니다.
    Google이 발급한 OAuth 토큰으로만 동작합니다.
    """

    def __init__(self, credentials: Credentials):
        self._creds = credentials
        self._service = build("gmail", "v1", credentials=self._creds)
        self.email_addr = self._get_email_address()

    def _get_email_address(self) -> str:
        profile = self._service.users().getProfile(userId="me").execute()
        return profile.get("emailAddress", "")

    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    #  팩토리 메서드 — 상황에 맞게 골라 쓰세요
    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

    @classmethod
    def from_auth_code(
        cls,
        auth_code: str,
        client_id: str,
        client_secret: str,
        redirect_uri: str = "postmessage",
    ) -> "GmailClient":
        """🌐 웹 연동용 — Google 로그인 팝업의 authorization code로 생성

        프론트엔드에서 Google Sign-In → auth code를 백엔드에 POST
        → 이 메서드 한 줄이면 Gmail 연동 완료.

        Args:
            auth_code:     프론트엔드에서 받은 authorization code
            client_id:     GCP OAuth 클라이언트 ID (환경변수 권장)
            client_secret: GCP OAuth 클라이언트 시크릿 (환경변수 권장)
            redirect_uri:  "postmessage" (팝업) 또는 콜백 URL

        Example:
            # FastAPI 엔드포인트
            @app.post("/api/gmail/connect")
            async def connect_gmail(body: dict):
                client = GmailClient.from_auth_code(
                    auth_code=body["code"],
                    client_id=os.environ["GOOGLE_CLIENT_ID"],
                    client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
                )
                return {"email": client.email_addr}
        """
        flow = Flow.from_client_config(
            {
                "web": {
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                    "token_uri": "https://oauth2.googleapis.com/token",
                }
            },
            scopes=SCOPES,
            redirect_uri=redirect_uri,
        )
        flow.fetch_token(code=auth_code)
        return cls(flow.credentials)

    @classmethod
    def from_tokens(
        cls,
        access_token: str,
        refresh_token: str,
        client_id: str,
        client_secret: str,
    ) -> "GmailClient":
        """🌐 웹 연동용 — 이미 보유한 토큰으로 생성

        DB에 저장해둔 refresh_token으로 세션을 복원할 때 사용.

        Args:
            access_token:  OAuth access token
            refresh_token: OAuth refresh token (자동 갱신용)
            client_id:     GCP OAuth 클라이언트 ID
            client_secret: GCP OAuth 클라이언트 시크릿

        Example:
            # DB에서 유저 토큰 로드 → GmailClient 복원
            user = db.get_user(user_id)
            client = GmailClient.from_tokens(
                access_token=user.google_access_token,
                refresh_token=user.google_refresh_token,
                client_id=os.environ["GOOGLE_CLIENT_ID"],
                client_secret=os.environ["GOOGLE_CLIENT_SECRET"],
            )
        """
        creds = Credentials(
            token=access_token,
            refresh_token=refresh_token,
            token_uri="https://oauth2.googleapis.com/token",
            client_id=client_id,
            client_secret=client_secret,
            scopes=SCOPES,
        )
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
        return cls(creds)

    @classmethod
    def from_credentials_dict(
        cls,
        token_info: dict,
        client_id: str,
        client_secret: str,
    ) -> "GmailClient":
        """🌐 웹 연동용 — 토큰 딕셔너리로 생성

        Args:
            token_info: {"access_token": "...", "refresh_token": "...", ...}
            client_id:  GCP OAuth 클라이언트 ID
            client_secret: GCP OAuth 클라이언트 시크릿
        """
        return cls.from_tokens(
            access_token=token_info["access_token"],
            refresh_token=token_info.get("refresh_token", ""),
            client_id=client_id,
            client_secret=client_secret,
        )

    @classmethod
    def from_local_auth(
        cls,
        credentials_file: str = "credentials.json",
        token_file: str = "token.json",
    ) -> "GmailClient":
        """🖥️ 로컬 테스트용 — 브라우저에서 Google 로그인

        최초 실행: 브라우저가 열리며 Google 로그인 → 권한 승인
        이후 실행: 저장된 토큰을 자동 재사용 (로그인 불필요)

        Args:
            credentials_file: GCP에서 받은 OAuth Client ID JSON 경로
            token_file: 토큰 캐시 파일 경로
        """
        creds = None

        if os.path.exists(token_file):
            creds = Credentials.from_authorized_user_file(token_file, SCOPES)

        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                if not os.path.exists(credentials_file):
                    raise FileNotFoundError(
                        f"\n❌ OAuth 클라이언트 파일을 찾을 수 없습니다: {credentials_file}\n\n"
                        f"   📌 이 파일은 개발자가 1회만 설정하면 됩니다:\n"
                        f"      1) Google Cloud Console → API 및 서비스 → 사용자 인증 정보\n"
                        f"      2) OAuth 2.0 클라이언트 ID 생성 (데스크톱 앱)\n"
                        f"      3) JSON 다운로드 → '{credentials_file}'로 저장\n"
                        f"      4) Gmail API 사용 설정\n"
                    )
                flow = InstalledAppFlow.from_client_secrets_file(
                    credentials_file, SCOPES
                )
                creds = flow.run_local_server(port=0)

            with open(token_file, "w") as f:
                f.write(creds.to_json())

        return cls(creds)

    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    #  토큰 내보내기 — 웹에서 DB에 저장할 때
    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

    def export_tokens(self) -> dict:
        """현재 토큰 정보를 딕셔너리로 내보냅니다.

        웹 백엔드에서 DB에 저장하거나, 다음 요청 시 from_tokens()로
        복원할 때 사용합니다.

        Returns:
            {"access_token": "...", "refresh_token": "...", ...}
        """
        return {
            "access_token": self._creds.token,
            "refresh_token": self._creds.refresh_token,
            "expiry": self._creds.expiry.isoformat() if self._creds.expiry else None,
            "email": self.email_addr,
        }

    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    #  이메일 읽기
    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

    def fetch_unread_emails(
        self, query: str = "", max_results: int = 5
    ) -> list[dict]:
        """읽지 않은 메일을 가져옵니다.

        Args:
            query: Gmail 검색 필터 (예: "견적", "from:partner@co.kr")
            max_results: 최대 개수 (1~10)

        Returns:
            메일 정보 dict 리스트
        """
        search_query = "is:unread"
        if query:
            search_query += f" {query}"

        results = (
            self._service.users()
            .messages()
            .list(userId="me", q=search_query, maxResults=max_results)
            .execute()
        )

        messages = results.get("messages", [])
        if not messages:
            return []

        emails = []
        for msg_ref in messages:
            msg = (
                self._service.users()
                .messages()
                .get(userId="me", id=msg_ref["id"], format="full")
                .execute()
            )

            headers = {h["name"]: h["value"] for h in msg["payload"]["headers"]}
            body = self._extract_body(msg["payload"])

            emails.append(
                {
                    "id": msg["id"],
                    "thread_id": msg["threadId"],
                    "message_id": headers.get("Message-ID", ""),
                    "subject": headers.get("Subject", "(제목 없음)"),
                    "from": headers.get("From", ""),
                    "to": headers.get("To", ""),
                    "date": headers.get("Date", ""),
                    "snippet": msg.get("snippet", ""),
                    "body": body[:3000],
                }
            )

        return emails

    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    #  초안(Draft) 저장
    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

    def create_draft(
        self,
        to: str,
        subject: str,
        body: str,
        in_reply_to: str | None = None,
    ) -> dict:
        """Gmail 임시보관함(Draft)에 초안을 저장합니다."""
        msg = MIMEText(body, "plain", "utf-8")
        msg["From"] = self.email_addr
        msg["To"] = to
        msg["Subject"] = subject
        if in_reply_to:
            msg["In-Reply-To"] = in_reply_to
            msg["References"] = in_reply_to

        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("utf-8")

        draft = (
            self._service.users()
            .drafts()
            .create(userId="me", body={"message": {"raw": raw}})
            .execute()
        )

        return {
            "draft_id": draft["id"],
            "to": to,
            "subject": subject,
            "status": "saved_to_drafts",
        }

    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    #  호환용 인터페이스
    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

    def connect(self) -> None:
        """호환용 — Gmail API는 별도 연결 불필요"""
        pass

    def disconnect(self) -> None:
        """호환용 — Gmail API는 연결 해제 불필요"""
        pass

    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    #  내부 헬퍼
    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

    @staticmethod
    def _extract_body(payload: dict) -> str:
        """Gmail API payload에서 텍스트 본문 추출"""
        if "body" in payload and payload["body"].get("data"):
            return base64.urlsafe_b64decode(payload["body"]["data"]).decode(
                "utf-8", errors="replace"
            )

        parts = payload.get("parts", [])

        for part in parts:
            if part.get("mimeType") == "text/plain" and part["body"].get("data"):
                return base64.urlsafe_b64decode(part["body"]["data"]).decode(
                    "utf-8", errors="replace"
                )

        for part in parts:
            if part.get("mimeType") == "text/html" and part["body"].get("data"):
                import re

                html = base64.urlsafe_b64decode(part["body"]["data"]).decode(
                    "utf-8", errors="replace"
                )
                return re.sub(r"<[^>]+>", "", html)

        for part in parts:
            if "parts" in part:
                result = GmailClient._extract_body(part)
                if result:
                    return result

        return "(본문을 읽을 수 없습니다)"
