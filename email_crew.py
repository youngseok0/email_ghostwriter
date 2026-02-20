"""이메일 대필 작가 — CrewAI 에이전트"""

import json
import os
from textwrap import dedent
from typing import Type

from crewai import Agent, Crew, Process, Task
from crewai.tools import BaseTool
from pydantic import BaseModel, Field


# ──────────────────────────────────────────────
# 구조화된 출력 모델
# ──────────────────────────────────────────────
class DraftVersion(BaseModel):
    """하나의 답장 초안"""
    tone: str = Field(description="톤 (예: 정중한 거절, 긍정적 수락, 조건부 수락, 독촉)")
    subject: str = Field(description="답장 제목")
    body: str = Field(description="답장 본문 전체")
    key_points: list[str] = Field(description="답장에 포함된 핵심 포인트")


class EmailReplyPlan(BaseModel):
    """하나의 메일에 대한 분석 및 답장 초안"""
    email_id: str = Field(description="원본 메일 ID")
    thread_id: str = Field(description="원본 스레드 ID")
    from_address: str = Field(description="보낸 사람 이메일")
    original_subject: str = Field(description="원본 메일 제목")
    summary: str = Field(description="원본 메일 요약 (2~3줄)")
    intent: str = Field(description="메일의 의도/목적 (예: 견적 요청, 미팅 제안, 독촉)")
    urgency: str = Field(description="긴급도 (높음/보통/낮음)")
    drafts: list[DraftVersion] = Field(description="답장 초안 목록 (2개 이상: 거절/수락 등)")


class GhostwriterReport(BaseModel):
    """최종 이메일 대필 리포트"""
    total_unread: int = Field(description="조회된 읽지 않은 메일 수")
    filter_query: str = Field(description="적용된 검색 필터")
    replies: list[EmailReplyPlan] = Field(description="각 메일별 분석 및 답장 초안")
    generated_at: str = Field(default="", description="생성 시각")


# ──────────────────────────────────────────────
# 커스텀 도구: 이메일 읽기
# ──────────────────────────────────────────────
class ReadEmailsInput(BaseModel):
    query: str = Field(
        default="",
        description="검색 필터 키워드 (예: '견적', '미팅', 'from:someone@example.com'). 비워두면 전체 읽지 않은 메일.",
    )
    max_results: int = Field(default=5, description="가져올 최대 메일 수 (1~10)")


class ReadEmailsTool(BaseTool):
    """Gmail에서 읽지 않은 메일을 가져오는 도구"""

    name: str = "read_unread_emails"
    description: str = (
        "Gmail에서 읽지 않은 메일을 가져옵니다. "
        "query로 키워드 필터를 추가할 수 있고, max_results로 개수를 제한합니다."
    )
    args_schema: Type[BaseModel] = ReadEmailsInput

    # GmailClient 객체는 외부에서 주입
    _gmail_client: object = None

    def __init__(self, gmail_client=None, **kwargs):
        super().__init__(**kwargs)
        self._gmail_client = gmail_client

    def _run(self, query: str = "", max_results: int = 5) -> str:
        if not self._gmail_client:
            return "❌ Gmail 클라이언트가 연결되지 않았습니다."

        try:
            max_results = min(max(1, max_results), 10)
            emails = self._gmail_client.fetch_unread_emails(
                query=query, max_results=max_results
            )
            if not emails:
                return "📭 조건에 맞는 읽지 않은 메일이 없습니다."

            entries = []
            for i, e in enumerate(emails, 1):
                entries.append(
                    f"--- 메일 {i} ---\n"
                    f"ID: {e['id']}\n"
                    f"Thread ID: {e['thread_id']}\n"
                    f"보낸 사람: {e['from']}\n"
                    f"제목: {e['subject']}\n"
                    f"날짜: {e['date']}\n"
                    f"요약: {e['snippet']}\n"
                    f"본문:\n{e['body']}\n"
                )
            return "\n".join(entries)
        except Exception as e:
            return f"메일 조회 중 오류: {e}"


# ──────────────────────────────────────────────
# 크루 정의
# ──────────────────────────────────────────────
class EmailGhostwriterCrew:
    """읽지 않은 이메일을 분석하고 답장 초안을 생성하는 크루"""

    def __init__(self, gmail_client, user_query: str = "", max_emails: int = 3):
        self.gmail_client = gmail_client
        self.user_query = user_query
        self.max_emails = max_emails
        self.read_tool = ReadEmailsTool(gmail_client=gmail_client)
        self.llm_model = "openai/gpt-5-mini-2025-08-07"

    def _build_agents(self) -> tuple[Agent, Agent]:
        analyzer = Agent(
            role="이메일 분석가",
            goal="읽지 않은 메일을 가져와서 내용·의도·긴급도를 파악",
            backstory=dedent("""\
                당신은 비즈니스 커뮤니케이션 전문가입니다.
                이메일의 맥락을 정확히 파악하고, 보낸 사람의 의도(요청, 제안, 독촉, 문의 등)를
                신속하게 분류합니다. 한국어와 영어 메일 모두 능숙하게 분석합니다.
                반드시 read_unread_emails 도구를 사용하여 실제 메일을 가져오세요."""),
            tools=[self.read_tool],
            llm=self.llm_model,
            verbose=True,
            allow_delegation=False,
        )

        ghostwriter = Agent(
            role="이메일 대필 작가",
            goal="각 메일에 대해 상황별 답장 초안(거절/수락 등)을 전문적으로 작성",
            backstory=dedent("""\
                당신은 10년 경력의 비즈니스 이메일 작성 전문가입니다.
                상대방의 감정을 배려하면서도 명확한 의사를 전달하는 데 탁월합니다.
                각 메일에 대해 최소 2가지 버전(예: 정중한 거절, 긍정적 수락)의
                답장 초안을 작성합니다.
                한국어 메일에는 한국어로, 영어 메일에는 영어로 답장합니다.
                비즈니스 매너와 격식을 지키면서도 자연스러운 문체를 사용합니다."""),
            llm=self.llm_model,
            verbose=True,
            allow_delegation=False,
        )

        return analyzer, ghostwriter

    def _build_tasks(self, analyzer: Agent, ghostwriter: Agent) -> list[Task]:
        analyze_task = Task(
            description=dedent(f"""\
                ## 수행 지침
                1. read_unread_emails 도구를 사용하여 읽지 않은 메일을 가져오세요.
                   - query: "{self.user_query}"
                   - max_results: {self.max_emails}
                2. 가져온 각 메일에 대해 다음을 분석하세요:
                   - **요약**: 메일 내용을 2~3줄로 정리
                   - **의도/목적**: 견적 요청, 미팅 제안, 독촉, 문의, 정보 공유 등
                   - **긴급도**: 높음/보통/낮음
                   - **답장에 꼭 포함해야 할 포인트**
                3. 메일의 원본 ID, Thread ID, 보낸 사람 주소를 반드시 기록하세요.
                   이 정보는 답장 초안 생성에 필수입니다.
                """),
            expected_output=dedent("""\
                각 메일별:
                - email_id, thread_id, from_address
                - 원본 제목
                - 요약 (2~3줄)
                - 의도/목적
                - 긴급도
                - 답장 시 포함할 핵심 포인트"""),
            agent=analyzer,
        )

        draft_task = Task(
            description=dedent("""\
                ## 수행 지침
                분석된 각 메일에 대해 **답장 초안**을 작성하세요.

                ### 각 메일당 최소 2가지 버전 작성:
                1. **정중한 거절** — 상대방 감정을 배려하면서 명확히 거절
                2. **긍정적 수락** — 호의적으로 수락하며 다음 단계 제안

                필요에 따라 추가 버전 작성:
                - **조건부 수락** — 특정 조건 하에 수락
                - **독촉 답장** — 부드럽지만 확실한 독촉
                - **정보 요청** — 추가 정보를 요청하며 보류

                ### 작성 규칙
                - 한국어 원본 → 한국어 답장, 영어 원본 → 영어 답장
                - 비즈니스 격식 유지 (존댓말)
                - 제목은 "Re: [원본 제목]" 형식
                - 인사말 → 본론 → 마무리 구조
                - 각 답장에 key_points 포함 (답장에 담긴 핵심 3가지)

                ### JSON 출력 필드
                - email_id, thread_id, from_address: 분석 단계에서 받은 값 그대로
                - original_subject: 원본 제목
                - summary: 원본 요약
                - intent: 의도
                - urgency: 긴급도
                - drafts: [{tone, subject, body, key_points}, ...]
                """),
            expected_output="GhostwriterReport JSON 스키마에 맞는 구조화된 결과",
            agent=ghostwriter,
            context=[analyze_task],
            output_json=GhostwriterReport,
        )

        return [analyze_task, draft_task]

    def run(self) -> dict:
        from datetime import datetime

        analyzer, ghostwriter = self._build_agents()
        tasks = self._build_tasks(analyzer, ghostwriter)

        crew = Crew(
            agents=[analyzer, ghostwriter],
            tasks=tasks,
            process=Process.sequential,
            verbose=True,
        )

        result = crew.kickoff()

        # CrewOutput에서 JSON dict 추출
        if hasattr(result, "json_dict") and result.json_dict:
            data = result.json_dict
        elif hasattr(result, "raw"):
            try:
                data = json.loads(result.raw)
            except (json.JSONDecodeError, TypeError):
                data = {"raw_output": str(result)}
        else:
            data = {"raw_output": str(result)}

        data["generated_at"] = datetime.now().isoformat()
        return data
