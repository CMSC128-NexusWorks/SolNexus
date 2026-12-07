FROM apache/airflow:2.10.5-python3.12

USER airflow
# dbt-core is pinned separately because dbt-postgres does not bound it tightly. The dbt project
# uses unit tests (>=1.8) and the generic-test "arguments:" block (>=1.10); 1.12 is the version
# it is tested on. dbt_project.yml repeats this bound as require-dbt-version.
RUN pip install --no-cache-dir "dbt-core>=1.12,<2.0" "dbt-postgres>=1.8,<2.0"
# Conversation enrichment (FR-13, docs/contracts/conversation-enrichment-v1.md) calls Gemini through Google's official
# google-genai SDK. 1.55.0 is the newest release that keeps Airflow 2.10.5's own pins (pydantic 2.10, anyio,
# google-auth, tenacity) untouched: google-genai 3.x requires pydantic >= 2.12.5. It needs httpx 0.28, a minor step
# from the image's 0.27 that the DAG import and Airflow test suites cover. Revisit both pins when Airflow is upgraded.
RUN pip install --no-cache-dir "google-genai==1.55.0" "httpx==0.28.1"
