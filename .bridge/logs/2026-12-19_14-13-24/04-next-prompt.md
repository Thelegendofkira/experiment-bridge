<execution_report run_id="2026-12-19_14-13-24" repo_name="NaviAgent" repo_id="f91ab76f">
  <applied_files>
    - UPDATED: backend/test_stealth.py
  </applied_files>

  <command_results>
    <command cmd="python test_stealth.py" cwd="backend" status="executed" exit_code="1" duration_ms="5552">
      test_block_detector_matrix (__main__.StealthAndCircuitBreakerTests.test_block_detector_matrix) ... ok
      test_live_patchright_local_server_stealth_and_zero_retry (__main__.StealthAndCircuitBreakerTests.test_live_patchright_local_server_stealth_and_zero_retry) ... FAIL
      test_pause_controller_and_api_routes (__main__.StealthAndCircuitBreakerTests.test_pause_controller_and_api_routes) ... ok
      test_windows_profile_quarantine_and_guards (__main__.StealthAndCircuitBreakerTests.test_windows_profile_quarantine_and_guards) ... ok
      
      ======================================================================
      FAIL: test_live_patchright_local_server_stealth_and_zero_retry (__main__.StealthAndCircuitBreakerTests.test_live_patchright_local_server_stealth_and_zero_retry)
      ----------------------------------------------------------------------
      Traceback (most recent call last):
        File "C:\personal\NaviAgent\backend\test_stealth.py", line 390, in test_live_patchright_local_server_stealth_and_zero_retry
          asyncio.run(run_e2e())
          ~~~~~~~~~~~^^^^^^^^^^^
        File "C:\Users\jmandadi\AppData\Local\Programs\Python\Python313\Lib\asyncio\runners.py", line 196, in run
          return runner.run(main)
                 ~~~~~~~~~~^^^^^^
        File "C:\Users\jmandadi\AppData\Local\Programs\Python\Python313\Lib\asyncio\runners.py", line 119, in run
          return self._loop.run_until_complete(task)
                 ~~~~~~~~~~~~~~~~~~~~~~~~~~~~~^^^^^^
        File "C:\Users\jmandadi\AppData\Local\Programs\Python\Python313\Lib\asyncio\base_events.py", line 726, in run_until_complete
          return future.result()
                 ~~~~~~~~~~~~~^^
        File "C:\personal\NaviAgent\backend\test_stealth.py", line 320, in run_e2e
          self.assertEqual(
          ~~~~~~~~~~~~~~~~^
              await page.evaluate("() => document.documentElement.dataset.domTampered"),
              ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
              "0",
              ^^^^
          )
          ^
      AssertionError: '1' != '0'
      - 1
      + 0
      
      
      ----------------------------------------------------------------------
      Ran 4 tests in 3.974s
      
      FAILED (failures=1)
    </command>
  </command_results>
</execution_report>
