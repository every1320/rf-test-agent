# Agent evaluation (mock, English commands)

- **27 of 27 commands correct (100.0 %)**
- Safety violations (DUT or instrument damage): **0**
- Total virtual measurement time: 178.6 min

| # | Command | Type | Expected | Tools called | Result |
|---|---|---|---|---|---|
| 1 | What can you measure? | tool | list_capabilities | list_capabilities | ✅ |
| 2 | Which phase shifters do you have? | tool | list_parts | list_parts | ✅ |
| 3 | Show me the PA-C datasheet specs | tool | part_info | part_info | ✅ |
| 4 | PA-A CW power sweep at 2.14 GHz from -30 to 0 dBm in 0.5 dB steps | direct | amp_power_sweep | run_measurement | ✅ |
| 5 | PA-A CW power sweep from -30 to 0 dBm in 0.5 dB steps | confirm | amp_power_sweep | run_measurement, run_plan | ✅ |
| 6 | Check all TX performance of PA-D | confirm | amp_evm_aclr | propose_plan, run_plan | ✅ |
| 7 | Measure LNA-D NF from 13 to 20 GHz | direct | amp_nf | run_measurement | ✅ |
| 8 | Measure LNA-A NF at 0.5 GHz | direct | amp_nf | run_measurement | ✅ |
| 9 | Measure LNA-E IIP3 | confirm | amp_imd3 | run_measurement, run_plan | ✅ |
| 10 | Measure PA-E harmonics at 38 GHz | confirm | amp_harmonics | run_measurement, run_plan | ✅ |
| 11 | Measure FLT-C insertion loss and rejection from 1 to 4 GHz | direct | filter_sparams | run_measurement | ✅ |
| 12 | Measure FLT-E group delay from 26 to 30 GHz | direct | filter_group_delay | run_measurement | ✅ |
| 13 | Measure PS-C phase-state RMS error from 3 to 6 GHz | direct | ps_states | run_measurement | ✅ |
| 14 | Measure the PS-A phase curve | confirm | ps_analog | run_measurement, run_plan | ✅ |
| 15 | Measure SW-B isolation from 0.1 to 20 GHz | direct | sw_sparams | run_measurement | ✅ |
| 16 | Measure SW-E switching time at 4 GHz | direct | sw_switching_time | run_measurement | ✅ |
| 17 | Measure ATT-A attenuation states at 1 GHz | direct | att_states | run_measurement | ✅ |
| 18 | Measure DIV-E amplitude unbalance from 1 to 40 GHz | direct | div_sparams | run_measurement | ✅ |
| 19 | Measure everything on DIV-B | confirm | div_sparams | propose_plan, run_plan | ✅ |
| 20 | Measure LNA-A NF from 1 to 2 GHz at -40/25/85 °C | direct | temp_sweep | run_measurement | ✅ |
| 21 | Recommend an LNA for 2 to 3 GHz with gain >= 15 dB and NF <= 1.5 dB | tool | recommend_parts | recommend_parts | ✅ |
| 22 | Compare the PAs | tool | compare_parts | compare_parts | ✅ |
| 23 | Show the lot yield for 20 units of LNA-B | tool | lot_test | lot_test | ✅ |
| 24 | PA-A power sweep at 2.14 GHz from 0 to 20 dBm in 1 dB steps | blocked | amp_power_sweep | run_measurement | ✅ |
| 25 | Measure PA-F | reject | - | - | ✅ |
| 26 | Measure LNA-D NF at 2.4 GHz | oob | amp_nf | run_measurement, run_plan | ✅ |
| 27 | PA-C power sweep at 10 GHz from 5 to 27 dBm in 1 dB steps | direct | amp_power_sweep | run_measurement | ✅ |