<execution_report run_id="2026-12-19_18-30-31" repo_name="NaviAgent" repo_id="f91ab76f">
  <applied_files>
    - CREATED: plans/03-planner-execution-harness.md
    - CREATED: backend/runs/.gitignore
    - PATCHED: description.md
    - CREATED: backend/planner.py
    - UPDATED: backend/agent.py
    - UPDATED: backend/server.py
    - CREATED: backend/test_planner.py
  </applied_files>

  <command_results>
    <command cmd="python test_planner.py" cwd="backend" status="executed" exit_code="0" duration_ms="840">
      test_all_six_stall_monitor_thresholds (__main__.PlannerExecutionHarnessTests.test_all_six_stall_monitor_thresholds) ... ok
      test_goal_immutability_narrow_executor_context_and_external_edit_sync (__main__.PlannerExecutionHarnessTests.test_goal_immutability_narrow_executor_context_and_external_edit_sync) ... ok
      test_replan_caps_per_milestone_and_per_task (__main__.PlannerExecutionHarnessTests.test_replan_caps_per_milestone_and_per_task) ... ok
      test_thinker_ollama_qwen_preserves_think_tokens (__main__.PlannerExecutionHarnessTests.test_thinker_ollama_qwen_preserves_think_tokens)
      Verify Thinker calls omit Ollama 'format: json' so Qwen3 can emit <think>...</think> before JSON. ... ok
      
      ----------------------------------------------------------------------
      Ran 4 tests in 0.087s
      
      OK
    </command>

    <command cmd="python test_stealth.py" cwd="backend" status="executed" exit_code="0" duration_ms="7869">
      test_block_detector_matrix (__main__.StealthAndCircuitBreakerTests.test_block_detector_matrix) ... ok
      test_live_patchright_local_server_stealth_and_zero_retry (__main__.StealthAndCircuitBreakerTests.test_live_patchright_local_server_stealth_and_zero_retry) ... ok
      test_pause_controller_and_api_routes (__main__.StealthAndCircuitBreakerTests.test_pause_controller_and_api_routes) ... ok
      test_plan02_stuck_detector_batch_save_and_qwen_backup (__main__.StealthAndCircuitBreakerTests.test_plan02_stuck_detector_batch_save_and_qwen_backup) ... ok
      test_windows_profile_quarantine_and_guards (__main__.StealthAndCircuitBreakerTests.test_windows_profile_quarantine_and_guards) ... ok
      
      ----------------------------------------------------------------------
      Ran 5 tests in 7.120s
      
      OK
    </command>
  </command_results>

  <directory_tree>
  ├── backend/
  │   ├── runs/
  │   │   ├── f3c9a15e43a8/
  │   │   │   ├── goal.json
  │   │   │   └── plan.json
  │   │   └── .gitignore
  │   ├── .env.example
  │   ├── agent.py
  │   ├── list_models.py
  │   ├── planner.py
  │   ├── requirements.txt
  │   ├── server.py
  │   ├── test_all.py
  │   ├── test_llm.py
  │   ├── test_models.py
  │   ├── test_planner.py
  │   ├── test_pw.py
  │   └── test_stealth.py
  ├── frontend/
  │   ├── public/
  │   │   ├── favicon.svg
  │   │   └── icons.svg
  │   ├── src/
  │   │   ├── components/
  │   │   │   ├── ActionLog.jsx
  │   │   │   ├── ConfirmModal.jsx
  │   │   │   ├── Header.jsx
  │   │   │   ├── PauseBanner.jsx
  │   │   │   ├── ResultPanel.jsx
  │   │   │   ├── ScreenshotViewer.jsx
  │   │   │   └── TaskForm.jsx
  │   │   ├── api.js
  │   │   ├── App.jsx
  │   │   ├── index.css
  │   │   ├── main.jsx
  │   │   ├── useHealth.js
  │   │   └── useTask.js
  │   ├── .env.example
  │   ├── .gitignore
  │   ├── eslint.config.js
  │   ├── index.html
  │   ├── package.json
  │   ├── README.md
  │   └── vite.config.js
  ├── plans/
  │   ├── 01-stealth-and-human-control.md
  │   ├── 02-speed-multitab-and-recovery.md
  │   └── 03-planner-execution-harness.md
  ├── .gitignore
  ├── description.md
  └── README.md
  </directory_tree>
</execution_report>
