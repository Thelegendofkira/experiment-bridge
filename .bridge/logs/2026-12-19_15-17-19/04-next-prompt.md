<execution_report run_id="2026-12-19_15-17-19" repo_name="NaviAgent" repo_id="f91ab76f">
  <applied_files>
    - UPDATED: backend/test_models.py
  </applied_files>

  <command_results>
    <command cmd="python -u test_models.py" cwd="backend" status="executed" exit_code="0" duration_ms="22042">
      Testing 19 models concurrently (timeout=10s)...
      
      [FAIL      ]   277 ms | gemini-3-flash-preview               | 404 NOT_FOUND. {'error': {'code': 404, 'message': 'models/gemini-3-flash-preview is not found for API version v1, or is 
      [NAVI_READY]  7412 ms | gemini-helium                        | 
      [NAVI_READY]  7535 ms | gemini-3.5-flash-lite                | {"ok": true}
      [FAIL      ]   127 ms | gemini-decision-1                    | 404 NOT_FOUND. {'error': {'code': 404, 'message': 'models/gemini-decision-1 is not found for API version v1, or is not s
      [NAVI_READY]   768 ms | gemini-3.1-flash-lite                | {   "ok": true }
      [FAIL      ]   137 ms | gemini-live-1                        | 404 NOT_FOUND. {'error': {'code': 404, 'message': 'models/gemini-live-1 is not found for API version v1, or is not suppo
      [FAIL      ]   102 ms | gemini-live-duplex-1                 | 404 NOT_FOUND. {'error': {'code': 404, 'message': 'models/gemini-live-duplex-1 is not found for API version v1, or is no
      [FAIL      ]   168 ms | gemini-4-live-translate              | 404 NOT_FOUND. {'error': {'code': 404, 'message': 'models/gemini-4-live-translate is not found for API version v1, or is
      [FAIL      ]   290 ms | gemini-4-live                        | 404 NOT_FOUND. {'error': {'code': 404, 'message': 'models/gemini-4-live is not found for API version v1, or is not suppo
      [FAIL      ]    97 ms | gemini-3.8-live                      | 404 NOT_FOUND. {'error': {'code': 404, 'message': 'models/gemini-3.8-live is not found for API version v1, or is not sup
      [FAIL      ]   133 ms | gemini-3.8-live-extended-thinking    | 404 NOT_FOUND. {'error': {'code': 404, 'message': 'models/gemini-3.8-live-extended-thinking is not found for API version
      [FAIL      ]    89 ms | gemini-3.1-flash-live-preview        | 404 NOT_FOUND. {'error': {'code': 404, 'message': 'models/gemini-3.1-flash-live-preview is not found for API version v1,
      [FAIL      ]   167 ms | gemini-3.5-live-translate-preview    | 404 NOT_FOUND. {'error': {'code': 404, 'message': 'models/gemini-3.5-live-translate-preview is not found for API version
      [TIMEOUT   ] 10027 ms | gemini-4-hydrogen                    | Timed out after 10s
      [TIMEOUT   ] 10019 ms | gemini-3.6-flash                     | Timed out after 10s
      [TIMEOUT   ] 10014 ms | gemini-3.5-flash                     | Timed out after 10s
      [FAIL      ]   399 ms | gemma-4-26b-a4b-it                   | 503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. Spikes in demand 
      [TIMEOUT   ] 10006 ms | gemini-3.8-flash                     | Text fallback timed out after 10s
      [TIMEOUT   ] 10006 ms | gemma-4-31b-it                       | Timed out after 10s
      
      ============================================================================
      SUMMARY � WORKING MODELS FOR NAVIAGENT (Image + JSON, fastest first):
      ============================================================================
        OK    768 ms  gemini-3.1-flash-lite
        OK   7412 ms  gemini-helium
        OK   7535 ms  gemini-3.5-flash-lite
      
      Suggested backend/.env line:
        GEMINI_MODELS=gemini-3.1-flash-lite,gemini-helium,gemini-3.5-flash-lite
    </command>
  </command_results>
</execution_report>
