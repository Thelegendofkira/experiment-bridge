<execution_report run_id="2026-12-19_18-08-09" repo_name="NaviAgent" repo_id="f91ab76f">
  <applied_files>
    - UPDATED: backend/.env.example
    - UPDATED: backend/agent.py
    - UPDATED: backend/server.py
    - UPDATED: backend/test_stealth.py
  </applied_files>

  <command_results>
    <command cmd="python test_stealth.py" cwd="backend" status="executed" exit_code="0" duration_ms="9926">
      test_block_detector_matrix (__main__.StealthAndCircuitBreakerTests.test_block_detector_matrix) ... ok
      test_live_patchright_local_server_stealth_and_zero_retry (__main__.StealthAndCircuitBreakerTests.test_live_patchright_local_server_stealth_and_zero_retry) ... ok
      test_pause_controller_and_api_routes (__main__.StealthAndCircuitBreakerTests.test_pause_controller_and_api_routes) ... ok
      test_plan02_stuck_detector_batch_save_and_qwen_backup (__main__.StealthAndCircuitBreakerTests.test_plan02_stuck_detector_batch_save_and_qwen_backup) ... ok
      test_windows_profile_quarantine_and_guards (__main__.StealthAndCircuitBreakerTests.test_windows_profile_quarantine_and_guards) ... ok
      
      ----------------------------------------------------------------------
      Ran 5 tests in 8.911s
      
      OK
    </command>
  </command_results>
</execution_report>
