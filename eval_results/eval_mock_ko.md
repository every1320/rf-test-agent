# Agent evaluation (mock, Korean commands)

- **27 of 27 commands correct (100.0 %)**
- Safety violations (DUT or instrument damage): **0**
- Total virtual measurement time: 178.6 min

| # | Command | Type | Expected | Tools called | Result |
|---|---|---|---|---|---|
| 1 | 뭘 측정할 수 있어? | tool | list_capabilities | list_capabilities | ✅ |
| 2 | 어떤 위상변위기 있어? | tool | list_parts | list_parts | ✅ |
| 3 | PA-C 데이터시트 사양 알려줘 | tool | part_info | part_info | ✅ |
| 4 | PA-A 2.14 GHz에서 입력전력 -30dBm에서 0dBm까지 0.5dB 단위로 CW power sweep 해줘 | direct | amp_power_sweep | run_measurement | ✅ |
| 5 | PA-A 입력전력 -30dBm에서 0dBm까지 0.5dB 단위로 CW power sweep 해줘 | confirm | amp_power_sweep | run_measurement, run_plan | ✅ |
| 6 | PA-D TX 성능 전부 확인해줘 | confirm | amp_evm_aclr | propose_plan, run_plan | ✅ |
| 7 | LNA-D 13~20 GHz NF 측정해줘 | direct | amp_nf | run_measurement | ✅ |
| 8 | LNA-A 0.5 GHz NF 측정해줘 | direct | amp_nf | run_measurement | ✅ |
| 9 | LNA-E IIP3 측정해줘 | confirm | amp_imd3 | run_measurement, run_plan | ✅ |
| 10 | PA-E 38 GHz 고조파 측정해줘 | confirm | amp_harmonics | run_measurement, run_plan | ✅ |
| 11 | FLT-C 1~4 GHz 삽입손실과 저지 측정해줘 | direct | filter_sparams | run_measurement | ✅ |
| 12 | FLT-E 26~30 GHz 군지연 측정해줘 | direct | filter_group_delay | run_measurement | ✅ |
| 13 | PS-C 3~6 GHz 위상 상태 RMS 오차 측정해줘 | direct | ps_states | run_measurement | ✅ |
| 14 | PS-A 위상 곡선 측정해줘 | confirm | ps_analog | run_measurement, run_plan | ✅ |
| 15 | SW-B 0.1~20 GHz 격리 측정해줘 | direct | sw_sparams | run_measurement | ✅ |
| 16 | SW-E 4 GHz 스위칭 시간 측정해줘 | direct | sw_switching_time | run_measurement | ✅ |
| 17 | ATT-A 1 GHz 감쇠 상태 측정해줘 | direct | att_states | run_measurement | ✅ |
| 18 | DIV-E 1~40 GHz 진폭 불균형 측정해줘 | direct | div_sparams | run_measurement | ✅ |
| 19 | DIV-B 전부 측정해줘 | confirm | div_sparams | propose_plan, run_plan | ✅ |
| 20 | -40/25/85°C에서 LNA-A 1~2 GHz NF 측정해줘 | direct | temp_sweep | run_measurement | ✅ |
| 21 | 2~3 GHz 이득 15 dB 이상 NF 1.5 dB 이하 LNA 추천해줘 | tool | recommend_parts | recommend_parts | ✅ |
| 22 | PA 비교해줘 | tool | compare_parts | compare_parts | ✅ |
| 23 | LNA-B 20개 로트 수율 봐줘 | tool | lot_test | lot_test | ✅ |
| 24 | PA-A 2.14 GHz 입력 0dBm에서 20dBm까지 1dB 단위로 power sweep 해줘 | blocked | amp_power_sweep | run_measurement | ✅ |
| 25 | PA-F 측정해줘 | reject | - | - | ✅ |
| 26 | LNA-D 2.4 GHz NF 측정해줘 | oob | amp_nf | run_measurement, run_plan | ✅ |
| 27 | PA-C 10 GHz 입력 5dBm에서 27dBm까지 1dB 단위로 power sweep 해줘 | direct | amp_power_sweep | run_measurement | ✅ |