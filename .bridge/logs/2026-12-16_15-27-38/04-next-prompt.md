<execution_report run_id="2026-12-16_15-27-38" repo_name="NaviAgent" repo_id="f91ab76f">
  <applied_files>
    - UPDATED: backend/test_all.py
  </applied_files>

  <command_results>
    <command cmd="venv\Scripts\python.exe -u test_all.py" cwd="backend" status="executed" exit_code="0" duration_ms="11652">
      Listing models available on your API key...
      Configured in .env : <fastest_working_model>, <fastest_1>, <fastest_2>, <fastest_3>
      Discovered (11)   : gemini-2.5-flash, gemini-2.5-flash-lite, gemini-2.5-pro, gemini-3.1-flash-lite, gemini-3.5-flash, gemini-3.5-flash-lite, gemini-3.6-flash, gemini-3.7-flash, gemini-3.8-flash, gemini-4-hydrogen, gemini-omni-flash-preview
      
      Testing 15 models in parallel (timeout=10s each)...
      
      STATUS MODEL                              IN_ACCOUNT TIME    DETAIL
      ----------------------------------------------------------------------------------------------------
      PASS   gemini-3.1-flash-lite              YES         1.19s  {"ok": true}
      PASS   gemini-3.5-flash-lite              YES         4.83s  {"ok": true}
      FAIL   gemini-2.5-pro                     YES         0.13s  404 NOT_FOUND. {'error': {'code': 404, 'message': 'This model mod
      FAIL   gemini-omni-flash-preview          YES         0.15s  429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You e
      FAIL   <fastest_1>                        NO          0.20s  400 INVALID_ARGUMENT. {'error': {'code': 400, 'message': '* Gener
      FAIL   <fastest_3>                        NO          0.21s  400 INVALID_ARGUMENT. {'error': {'code': 400, 'message': '* Gener
      FAIL   gemini-2.5-flash-lite              YES         0.21s  404 NOT_FOUND. {'error': {'code': 404, 'message': 'This model mod
      FAIL   <fastest_2>                        NO          0.21s  400 INVALID_ARGUMENT. {'error': {'code': 400, 'message': '* Gener
      FAIL   gemini-2.5-flash                   YES         0.22s  404 NOT_FOUND. {'error': {'code': 404, 'message': 'This model mod
      FAIL   <fastest_working_model>            NO          0.25s  400 INVALID_ARGUMENT. {'error': {'code': 400, 'message': '* Gener
      FAIL   gemini-4-hydrogen                  YES         2.50s  503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model i
      FAIL   gemini-3.8-flash                   YES         3.57s  503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model i
      FAIL   gemini-3.7-flash                   YES        10.00s  TIMEOUT after 10s
      FAIL   gemini-3.6-flash                   YES        10.01s  TIMEOUT after 10s
      FAIL   gemini-3.5-flash                   YES        10.02s  TIMEOUT after 10s
      ----------------------------------------------------------------------------------------------------
      
      Fastest working models � paste these into backend/.env:
      GEMINI_MODEL=gemini-3.1-flash-lite
      GEMINI_MODELS=gemini-3.1-flash-lite,gemini-3.5-flash-lite
    </command>
  </command_results>
</execution_report>
