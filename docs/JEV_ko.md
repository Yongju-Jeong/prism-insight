# Jev로 요약 검수·뉴스 분류·손실 복기하기

저장소 루트의 `.env`에 [TypeSafe 콘솔](https://console.typesafe.ai/keys)에서 발급한 키를 넣고 필요한 기능만 켠 뒤 프로세스를 다시 시작합니다. 기존 환경 변수가 파일보다 우선합니다. 아래는 요약 검수만 켜는 예입니다.

```dotenv
TYPESAFE_API_KEY=
JEV_MODEL=jev-1.16.0
JEV_SUMMARY_ENABLED=true
JEV_NEWS_ENABLED=false
JEV_JOURNAL_ENABLED=false
```

키는 로컬 `.env`에만 보관합니다. 예제 파일과 Git에 실제 키를 넣지 마세요. 켠 기능의 자료가 외부 서비스로 전송되며 [요금](https://typesafe.ai/pricing)이 발생할 수 있습니다. 보고서, KIS 자료, 일지에 포함된 민감한 내용과 외부 제공 권한을 먼저 확인하세요.

## 각 기능의 판단과 영향

| 설정 | TypeSafe로 보내는 자료 | 적용 위치 |
|---|---|---|
| JEV_SUMMARY_ENABLED | 평가 기준, 원본 요청과 보고서, 포함된 시세 근거, 요약 초안 | 한국·미국 텔레그램 요약의 평가 호출을 대체합니다. 기존 AI가 초안 작성과 수정을 담당합니다. |
| JEV_NEWS_ENABLED | 종목 코드와 KIS 뉴스 제목 행 최대 40개 | 보고서 생성 시 원문 아래에 행별 분류를 붙입니다. 제목을 삭제하거나 순서를 변경하지 않습니다. |
| JEV_JOURNAL_ENABLED | 손실 거래의 매도 사유, 한 줄 요약, 판단 평가 텍스트 | 아래 명령을 직접 실행할 때만 전송합니다. 계좌번호, 종목 코드, 주문 수량 등의 별도 열은 읽지 않습니다. 자유 서술에 들어간 정보는 자동 가림 처리되지 않습니다. |

[System One API](https://docs.typesafe.ai/introduction/quickstart)의 Choice 질문을 사용합니다. 기본값은 모두 꺼짐입니다. 키 누락, 시간 초과, 응답 오류가 있으면 요약은 기존 평가기를 사용하고 뉴스는 원문을 유지합니다. 자동 재시도는 없습니다. 요청당 대기 한도는 10초입니다. 입력이 모델 한도를 넘어서 거부돼도 같은 방식으로 처리합니다.

- 요약은 정확성, 주요 내용, 표현·형식, 경고문을 한 번에 평가합니다. 하나라도 불명확하거나 신뢰도가 0.80 미만이면 기존 평가기로 넘깁니다. 명확한 실패는 항목별 고정 피드백으로 수정을 요청합니다. 신뢰도 기준은 실험값이며 숫자 일치나 투자 성과를 보장하지 않습니다.
- 뉴스는 event(기업 사건), risk(잠재 위험), context(배경), unclear(불명확)로 분류합니다. 신뢰도가 낮으면 unclear로 표시합니다. 제목만 사용하므로 사실 확인을 대신할 수 없습니다. 보고서를 매수 분석에도 쓰므로 분류가 후속 해석에 간접 영향을 줄 수 있습니다. 매수·매도·손절·수량·주문 규칙은 변경하지 않습니다.
- API 비용과 시간 절감은 실제 사용량에 따라 달라집니다. 뉴스는 호출이 추가되며 검수 실패 시 기존 평가 호출 비용도 발생합니다.

## 저장된 손실 거래 복기

루트에서 `JEV_JOURNAL_ENABLED=true`와 키를 설정한 후 실제 SQLite 파일 경로를 지정합니다.

```shell
python -m tools.jev_review_losses "path/to/trading.sqlite" --limit 10
```

`trading_journal`에서 실현 손익률이 음수인 매도 기록을 ID 역순으로 읽습니다. 기본 10건, 최대 500건이며 건별 한 번 호출합니다. 매번 다시 실행하면 중복 과금될 수 있습니다. 결과는 한 줄에 한 건씩 JSON으로 출력하고 DB에는 기록하지 않습니다. 예시 결과는 다음과 같습니다.

```json
{"journal_id": 42, "hypothesis": "false_breakout", "confidence": 0.91}
```

원인 가설은 고점 추격(chasing), 가짜 돌파(false_breakout), 실적·사업 판단(fundamentals), 뉴스 과대평가(news), 시장 영향(market), 조기 청산(early_exit), 근거 부족(unknown)입니다. 신뢰도 0.80 미만도 unknown입니다. API 오류 시 unavailable을 표시하고 추가 전송을 멈춥니다. 원인을 확정하거나 매매 전략에 자동 반영하지 않습니다.

## 오프라인 검증

Jev에 보내는 질문과 선택지는 영어 템플릿을 사용합니다. 보고서, 뉴스 제목, 검수 대상 요약 등 근거 자료의 원문은 유지합니다.

KR 로컬 컨테이너의 주간 사용량 배치는 매주 일요일 07:00 KST에 월요일 00:00부터 집계 시각 직전까지 기록된 토큰과 추정 비용을 보냅니다. Jev와 OpenAI Agents가 돌려준 토큰을 `runtime/api-usage/usage.sqlite3`에 저장하며, Jev가 돌려준 응답이 검수에 채택되지 않아도 토큰을 기록합니다. OpenAI 구독 호출도 모델별 표준 API 단가로 환산하며, 캐시 정보가 없으면 일반 입력 단가를 적용합니다. 모델 단가나 토큰 수가 없는 경우 비용은 미산정으로 표시합니다.

발송 대상을 바꾸려면 `API_USAGE_TELEGRAM_CHAT_ID`를 설정합니다. 기본값은 운영 알림 채팅이며, 운영 알림 채팅이 없으면 기존 텔레그램 채널을 사용합니다. 전송 없이 볼 때는 `python -m tools.weekly_api_usage --dry-run`을 실행합니다.

```shell
python -m pytest -q tests/test_jev_review.py tests/test_telegram_summary_grounding.py tests/test_kr_news_titles.py tests/test_us_news_titles.py tests/test_news_competitive_evidence_contract.py
```
