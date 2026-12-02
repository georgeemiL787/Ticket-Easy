$env:LANGFUSE_PUBLIC_KEY='pk-lf-7d1766bb-d92c-43c3-a931-c07e65401d4d'
$env:LANGFUSE_SECRET_KEY='sk-lf-401fc610-5581-43f3-972b-e7cc1aa8ce41'
$env:LANGFUSE_HOST='https://us.cloud.langfuse.com'
$env:AGENT_AUTH_REQUIRED='0'
.venv\Scripts\python.exe -m uvicorn agent_service.api.app:app --app-dir src --port 8010
