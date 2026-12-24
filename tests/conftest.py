"""개인 .env 설정과 상관없이 테스트는 언어 모델 없이 돈다."""

import os

os.environ["LLM_PROVIDER"] = "template"
