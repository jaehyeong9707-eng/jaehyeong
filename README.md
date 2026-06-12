# 소비생활패턴분석 웹 서비스

Flask, SQLite, HTML/CSS/JS로 만든 소비생활패턴분석 웹 서비스입니다.
수기 입력뿐 아니라 CSV/이미지 업로드, Ctrl+V 이미지 붙여넣기, 드래그 앤 드롭 업로드 후 미리보기 검수를 지원합니다.

## 실행 방법

프로젝트 폴더에서 아래 파일을 더블클릭합니다.

```text
소비패턴분석_실행.bat
```

실행 후 브라우저에서 아래 주소가 자동으로 열립니다.

```text
http://127.0.0.1:5000
```

## 업로드 중심 흐름

```text
은행/카드 앱 이용내역 캡처
→ 업로드 페이지에서 Ctrl+V 붙여넣기 또는 파일 선택
→ OCR/CSV 자동 추출
→ 미리보기에서 날짜, 사용처, 금액, 결제수단 확인
→ 틀린 값만 수정
→ 확인한 항목 저장
→ 소비 목록/분석/차트에 반영
```

업로드 결과는 바로 DB에 저장되지 않습니다. 반드시 미리보기 화면에서 사용자가 확인한 뒤 저장해야 합니다.

## 지원 파일

- CSV: `.csv`
- 이미지: `.png`, `.jpg`, `.jpeg`, `.webp`, `.bmp`

CSV sample 파일은 아래 위치에 있습니다.

```text
static/sample_expenses.csv
```

CSV 권장 컬럼은 아래와 같습니다.

```text
spent_on,amount,place,category,payment_method,memo
```

`category`, `payment_method`, `memo`는 비워도 미리보기에서 수정할 수 있습니다.

## 이미지 OCR 안내

Python 패키지는 아래 파일에 반영되어 있습니다.

```text
requirements.txt
requirements-build.txt
```

포함된 OCR 관련 패키지:

```text
Pillow
pytesseract
```

주의: `pytesseract`는 Python 연결 패키지이고, 실제 OCR 엔진인 Tesseract OCR은 `tesseract.exe`입니다.
이 프로젝트는 시스템 PATH보다 프로젝트 내부 OCR 엔진을 먼저 찾습니다.

앱은 아래 순서로 OCR 엔진을 찾습니다.

```text
프로젝트폴더\tesseract\tesseract.exe
프로젝트폴더\Tesseract-OCR\tesseract.exe
실행파일폴더\tesseract\tesseract.exe
실행파일폴더\_internal\tesseract\tesseract.exe
실행파일폴더의 상위 프로젝트폴더\tesseract\tesseract.exe
C:\Program Files\Tesseract-OCR\tesseract.exe
C:\Program Files (x86)\Tesseract-OCR\tesseract.exe
PATH에 등록된 tesseract
```

프로젝트 내부에 넣는 권장 구조는 아래와 같습니다.

```text
소비패턴분석/
└── tesseract/
    ├── tesseract.exe
    └── tessdata/
        ├── kor.traineddata
        └── eng.traineddata
```

위 구조로 파일을 넣고 앱을 다시 실행하면 PATH 설정 없이 OCR을 사용할 수 있습니다.
`tessdata` 폴더가 있으면 앱이 자동으로 `TESSDATA_PREFIX`를 설정합니다.

## OCR 후처리 규칙

- `2026-04-17`, `2026.04.17`, `4월 17일`, `04.17` 같은 날짜를 인식합니다.
- 날짜가 별도 줄에 있고 그 아래 거래가 이어지는 카드/은행 앱 목록 형태를 고려합니다.
- 금액에서 쉼표와 `원`을 제거해 숫자로 정리합니다.
- 사용처 문자열에서 `승인`, `결제`, `카드`, `체크`, `신용`, `잔액` 같은 불필요한 단어를 제거합니다.
- `체크`, `신용`, `현금`, `이체`, `페이` 같은 단어로 결제수단을 추정합니다.
- 사용처 기반으로 카테고리를 자동 추천합니다.

## 주요 기능

- 소비 내역 추가, 조회, 수정, 삭제
- 소비내역 CSV 업로드
- 소비내역 이미지 업로드
- Ctrl+V 이미지 붙여넣기 업로드
- 드래그 앤 드롭 업로드
- 업로드 데이터 추출 후 미리보기
- 미리보기에서 항목 수정 후 저장
- 홈 대시보드 요약 카드
- Chart.js 분석 차트
- 카테고리별 예산 설정
- 검색, 필터, 정렬

## 주요 화면

- `/`: 홈 대시보드
- `/expenses`: 소비 목록
- `/expenses/new`: 수기 입력
- `/analysis`: 차트 분석
- `/budgets`: 예산 관리
- `/upload`: 소비내역 업로드
- `/upload/preview`: 업로드 추출 결과 미리보기

## DB 구조

업로드 미리보기 데이터는 임시 세션에 저장됩니다.
사용자가 저장 버튼을 누른 뒤에만 `expenses` 테이블에 저장됩니다.

```sql
CREATE TABLE IF NOT EXISTS expenses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    spent_on TEXT NOT NULL,
    amount INTEGER NOT NULL,
    place TEXT NOT NULL,
    category TEXT NOT NULL,
    payment_method TEXT NOT NULL,
    memo TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
```

예산 기능용 `budgets` 테이블도 유지합니다.

```sql
CREATE TABLE IF NOT EXISTS budgets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL UNIQUE,
    monthly_limit INTEGER NOT NULL DEFAULT 0,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
```
