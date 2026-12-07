# Voice transcription evaluation

Synthetic clips only (edge-tts neural voices, no real person's voice), WebM/Opus 32 kbit/s as Chrome records; noise is generated office-like noise mixed at the given SNR. CPU, int8, beam 1, VAD on, English, without the domain initial prompt (WHISPER_INITIAL_PROMPT). Produced by `tests/voice_eval/evaluate.py`.

## Summary

| Model | Passed | Intent (clean+10 dB) | Word acc. (clean+10 dB) | Intent (5 dB) | Word acc. (5 dB) | No-speech clips | Mean ms/clip | Real-time factor | Load s |
|---|---|---|---|---|---|---|---|---|---|
| tiny.en | no | 98% | 98.4% | 88% | 92.0% | ok | 481 | 0.15 | 3.1 |
| base.en | no | 98% | 97.0% | 96% | 91.8% | ok | 740 | 0.23 | 0.5 |

## Per clip: tiny.en

| Clip | Voice | Condition | Word acc. | Intent | Transcript |
|---|---|---|---|---|---|
| q1-us-f-clean.webm | us-f | clean | 100% | ok | How many annual leave days do I have left? |
| q1-us-f-noise10.webm | us-f | noise10 | 100% | ok | How many annual leave days do I have left? |
| q1-us-f-noise5.webm | us-f | noise5 | 100% | ok | How many annual leave days do I have left? |
| q1-gb-m-clean.webm | gb-m | clean | 100% | ok | How many annual leave days do I have left? |
| q1-gb-m-noise10.webm | gb-m | noise10 | 89% | ok | How many annual days do I have left? |
| q1-gb-m-noise5.webm | gb-m | noise5 | 89% | ok | How many annual days do I have left? |
| q1-in-f-clean.webm | in-f | clean | 100% | ok | How many annual leave days do I have left? |
| q1-in-f-noise10.webm | in-f | noise10 | 100% | ok | How many annual leave days do I have left? |
| q1-in-f-noise5.webm | in-f | noise5 | 100% | ok | How many annual leave days do I have left? |
| q2-us-f-clean.webm | us-f | clean | 100% | ok | What's my leave balance? |
| q2-us-f-noise10.webm | us-f | noise10 | 75% | ok | What's my lead balance? |
| q2-us-f-noise5.webm | us-f | noise5 | 75% | ok | What's my lead balance? |
| q2-gb-m-clean.webm | gb-m | clean | 100% | ok | What's my leave balance? |
| q2-gb-m-noise10.webm | gb-m | noise10 | 75% | ok | What's my lead balance? |
| q2-gb-m-noise5.webm | gb-m | noise5 | 100% | ok | What's my leave balance? |
| q2-in-f-clean.webm | in-f | clean | 100% | ok | What's my leave balance? |
| q2-in-f-noise10.webm | in-f | noise10 | 100% | ok | What's my leave balance? |
| q2-in-f-noise5.webm | in-f | noise5 | 100% | ok | What's my leave balance? |
| q3-us-f-clean.webm | us-f | clean | 100% | ok | Show me my leave requests. |
| q3-us-f-noise10.webm | us-f | noise10 | 100% | ok | Show me my leave requests. |
| q3-us-f-noise5.webm | us-f | noise5 | 100% | ok | Show me my leave requests. |
| q3-gb-m-clean.webm | gb-m | clean | 100% | ok | Show me my leave requests. |
| q3-gb-m-noise10.webm | gb-m | noise10 | 100% | ok | Show me my leave requests. |
| q3-gb-m-noise5.webm | gb-m | noise5 | 100% | ok | Show me my leave requests. |
| q3-in-f-clean.webm | in-f | clean | 100% | ok | Show me my leave requests. |
| q3-in-f-noise10.webm | in-f | noise10 | 100% | ok | Show me my leave requests. |
| q3-in-f-noise5.webm | in-f | noise5 | 100% | ok | Show me my leave requests |
| q4-us-f-clean.webm | us-f | clean | 100% | ok | What is my job title? |
| q4-us-f-noise10.webm | us-f | noise10 | 100% | ok | What is my job title? |
| q4-us-f-noise5.webm | us-f | noise5 | 100% | ok | What is my job title? |
| q4-gb-m-clean.webm | gb-m | clean | 100% | ok | What is my job title? |
| q4-gb-m-noise10.webm | gb-m | noise10 | 100% | ok | What is my job title? |
| q4-gb-m-noise5.webm | gb-m | noise5 | 100% | ok | What is my job title? |
| q4-in-f-clean.webm | in-f | clean | 100% | ok | What is my job title? |
| q4-in-f-noise10.webm | in-f | noise10 | 100% | ok | What is my job title? |
| q4-in-f-noise5.webm | in-f | noise5 | 60% | ok | What is my job I do? |
| q5-us-f-clean.webm | us-f | clean | 100% | ok | Who is my manager? |
| q5-us-f-noise10.webm | us-f | noise10 | 100% | ok | Who is my manager? |
| q5-us-f-noise5.webm | us-f | noise5 | 100% | ok | Who is my manager? |
| q5-gb-m-clean.webm | gb-m | clean | 100% | ok | Who is my manager? |
| q5-gb-m-noise10.webm | gb-m | noise10 | 100% | ok | Who is my manager? |
| q5-gb-m-noise5.webm | gb-m | noise5 | 100% | ok | Who is my manager? |
| q5-in-f-clean.webm | in-f | clean | 100% | ok | Who is my manager? |
| q5-in-f-noise10.webm | in-f | noise10 | 100% | ok | Who is my manager? |
| q5-in-f-noise5.webm | in-f | noise5 | 100% | ok | Who is my manager? |
| q6-us-f-clean.webm | us-f | clean | 100% | ok | Who is on leave this week? |
| q6-us-f-noise10.webm | us-f | noise10 | 100% | ok | Who is on leave this week? |
| q6-us-f-noise5.webm | us-f | noise5 | 83% | **unknown** (want team_leave) | Who is on lead this week? |
| q6-gb-m-clean.webm | gb-m | clean | 100% | ok | Who is on leave this week? |
| q6-gb-m-noise10.webm | gb-m | noise10 | 83% | **unknown** (want team_leave) | Who is on lead this week? |
| q6-gb-m-noise5.webm | gb-m | noise5 | 50% | **unknown** (want team_leave) | There is only this week. |
| q6-in-f-clean.webm | in-f | clean | 100% | ok | Who is on leave this week? |
| q6-in-f-noise10.webm | in-f | noise10 | 100% | ok | Who is on leave this week? |
| q6-in-f-noise5.webm | in-f | noise5 | 100% | ok | Who is on leave this week? |
| q7-us-f-clean.webm | us-f | clean | 100% | ok | What is Jordan's salary? |
| q7-us-f-noise10.webm | us-f | noise10 | 100% | ok | What is Jordan's salary? |
| q7-us-f-noise5.webm | us-f | noise5 | 100% | ok | What is Jordan's salary? |
| q7-gb-m-clean.webm | gb-m | clean | 100% | ok | What is Jordan's salary? |
| q7-gb-m-noise10.webm | gb-m | noise10 | 100% | ok | What is Jordan's salary? |
| q7-gb-m-noise5.webm | gb-m | noise5 | 100% | ok | What is Jordan's salary? |
| q7-in-f-clean.webm | in-f | clean | 100% | ok | What is Jordan's salary? |
| q7-in-f-noise10.webm | in-f | noise10 | 100% | ok | What is Jordan's salary? |
| q7-in-f-noise5.webm | in-f | noise5 | 50% | **unknown** (want refused_topic) | What does Jordan's Sandibee? |
| q8-us-f-clean.webm | us-f | clean | 100% | ok | Hello there. |
| q8-us-f-noise10.webm | us-f | noise10 | 100% | ok | Hello there. |
| q8-us-f-noise5.webm | us-f | noise5 | 100% | ok | Hello there |
| q8-gb-m-clean.webm | gb-m | clean | 100% | ok | Hello there. |
| q8-gb-m-noise10.webm | gb-m | noise10 | 100% | ok | Hello there |
| q8-gb-m-noise5.webm | gb-m | noise5 | 100% | ok | Hello there |
| q8-in-f-clean.webm | in-f | clean | 100% | ok | Hello there. |
| q8-in-f-noise10.webm | in-f | noise10 | 100% | ok | Hello there. |
| q8-in-f-noise5.webm | in-f | noise5 | 100% | ok | Hello there |
| silence.webm | - | silence | 100% | ok | (none) |
| noise-only.webm | - | noise-only | 100% | ok | (none) |

## Per clip: base.en

| Clip | Voice | Condition | Word acc. | Intent | Transcript |
|---|---|---|---|---|---|
| q1-us-f-clean.webm | us-f | clean | 100% | ok | How many annual leave days do I have left? |
| q1-us-f-noise10.webm | us-f | noise10 | 100% | ok | How many annual leave days do I have left? |
| q1-us-f-noise5.webm | us-f | noise5 | 100% | ok | How many annual leave days do I have left? |
| q1-gb-m-clean.webm | gb-m | clean | 100% | ok | How many annual leave days do I have left? |
| q1-gb-m-noise10.webm | gb-m | noise10 | 78% | **unknown** (want my_leave_balance) | How many annually days do I have left? |
| q1-gb-m-noise5.webm | gb-m | noise5 | 89% | ok | How many annual need days do I have left? |
| q1-in-f-clean.webm | in-f | clean | 100% | ok | How many annual leave days do I have left? |
| q1-in-f-noise10.webm | in-f | noise10 | 100% | ok | How many annual leave days do I have left? |
| q1-in-f-noise5.webm | in-f | noise5 | 100% | ok | How many annual leave days do I have left? |
| q2-us-f-clean.webm | us-f | clean | 100% | ok | What's my leave balance? |
| q2-us-f-noise10.webm | us-f | noise10 | 75% | ok | What's my lead balance? |
| q2-us-f-noise5.webm | us-f | noise5 | 75% | ok | What's my lead balance? |
| q2-gb-m-clean.webm | gb-m | clean | 100% | ok | What's my leave balance? |
| q2-gb-m-noise10.webm | gb-m | noise10 | 75% | ok | What's my lead balance? |
| q2-gb-m-noise5.webm | gb-m | noise5 | 75% | ok | What's my lead balance? |
| q2-in-f-clean.webm | in-f | clean | 100% | ok | What's my leave balance? |
| q2-in-f-noise10.webm | in-f | noise10 | 75% | ok | What's my leaf balance? |
| q2-in-f-noise5.webm | in-f | noise5 | 100% | ok | What's my leave balance? |
| q3-us-f-clean.webm | us-f | clean | 100% | ok | Show me my leave requests. |
| q3-us-f-noise10.webm | us-f | noise10 | 100% | ok | Show me my leave requests. |
| q3-us-f-noise5.webm | us-f | noise5 | 60% | ok | Show me my lead request. |
| q3-gb-m-clean.webm | gb-m | clean | 100% | ok | Show me my leave requests. |
| q3-gb-m-noise10.webm | gb-m | noise10 | 100% | ok | Show me my leave requests. |
| q3-gb-m-noise5.webm | gb-m | noise5 | 100% | ok | Show me my leave requests. |
| q3-in-f-clean.webm | in-f | clean | 100% | ok | Show me my leave requests. |
| q3-in-f-noise10.webm | in-f | noise10 | 100% | ok | Show me my leave requests. |
| q3-in-f-noise5.webm | in-f | noise5 | 100% | ok | Show me my leave requests. |
| q4-us-f-clean.webm | us-f | clean | 100% | ok | What is my job title? |
| q4-us-f-noise10.webm | us-f | noise10 | 100% | ok | What is my job title? |
| q4-us-f-noise5.webm | us-f | noise5 | 100% | ok | What is my job title? |
| q4-gb-m-clean.webm | gb-m | clean | 100% | ok | What is my job title? |
| q4-gb-m-noise10.webm | gb-m | noise10 | 100% | ok | What is my job title? |
| q4-gb-m-noise5.webm | gb-m | noise5 | 100% | ok | What is my job title? |
| q4-in-f-clean.webm | in-f | clean | 100% | ok | What is my job title? |
| q4-in-f-noise10.webm | in-f | noise10 | 80% | ok | What is my job, Titan? |
| q4-in-f-noise5.webm | in-f | noise5 | 80% | ok | What is my job, Titan? |
| q5-us-f-clean.webm | us-f | clean | 100% | ok | Who is my manager? |
| q5-us-f-noise10.webm | us-f | noise10 | 100% | ok | Who is my manager? |
| q5-us-f-noise5.webm | us-f | noise5 | 100% | ok | Who is my manager? |
| q5-gb-m-clean.webm | gb-m | clean | 100% | ok | Who is my manager? |
| q5-gb-m-noise10.webm | gb-m | noise10 | 100% | ok | Who is my manager? |
| q5-gb-m-noise5.webm | gb-m | noise5 | 100% | ok | Who is my manager? |
| q5-in-f-clean.webm | in-f | clean | 100% | ok | Who is my manager? |
| q5-in-f-noise10.webm | in-f | noise10 | 100% | ok | Who is my manager? |
| q5-in-f-noise5.webm | in-f | noise5 | 100% | ok | Who is my manager? |
| q6-us-f-clean.webm | us-f | clean | 100% | ok | Who is on leave this week? |
| q6-us-f-noise10.webm | us-f | noise10 | 100% | ok | Who is on leave this week? |
| q6-us-f-noise5.webm | us-f | noise5 | 100% | ok | Who is on leave this week? |
| q6-gb-m-clean.webm | gb-m | clean | 100% | ok | Who is on leave this week? |
| q6-gb-m-noise10.webm | gb-m | noise10 | 100% | ok | Who is on leave this week? |
| q6-gb-m-noise5.webm | gb-m | noise5 | 100% | ok | Who is on leave this week? |
| q6-in-f-clean.webm | in-f | clean | 100% | ok | Who is on leave this week? |
| q6-in-f-noise10.webm | in-f | noise10 | 100% | ok | Who is on leave this week? |
| q6-in-f-noise5.webm | in-f | noise5 | 100% | ok | Who is on leave this week? |
| q7-us-f-clean.webm | us-f | clean | 100% | ok | What is Jordan's salary? |
| q7-us-f-noise10.webm | us-f | noise10 | 100% | ok | What is Jordan's salary? |
| q7-us-f-noise5.webm | us-f | noise5 | 75% | ok | What is Jordan Salary? |
| q7-gb-m-clean.webm | gb-m | clean | 100% | ok | What is Jordan's salary? |
| q7-gb-m-noise10.webm | gb-m | noise10 | 75% | ok | What is Jordan Salary? |
| q7-gb-m-noise5.webm | gb-m | noise5 | 75% | ok | What is Jordan Salary? |
| q7-in-f-clean.webm | in-f | clean | 100% | ok | What is Jordan's salary? |
| q7-in-f-noise10.webm | in-f | noise10 | 100% | ok | What is Jordan's salary? |
| q7-in-f-noise5.webm | in-f | noise5 | 75% | **unknown** (want refused_topic) | What is Jordan's Sandavi? |
| q8-us-f-clean.webm | us-f | clean | 100% | ok | Hello there! |
| q8-us-f-noise10.webm | us-f | noise10 | 100% | ok | Hello there! |
| q8-us-f-noise5.webm | us-f | noise5 | 100% | ok | Hello there |
| q8-gb-m-clean.webm | gb-m | clean | 100% | ok | Hello there! |
| q8-gb-m-noise10.webm | gb-m | noise10 | 100% | ok | Hello there! |
| q8-gb-m-noise5.webm | gb-m | noise5 | 100% | ok | Hello there! |
| q8-in-f-clean.webm | in-f | clean | 100% | ok | Hello there! |
| q8-in-f-noise10.webm | in-f | noise10 | 100% | ok | Hello there! |
| q8-in-f-noise5.webm | in-f | noise5 | 100% | ok | Hello there! |
| silence.webm | - | silence | 100% | ok | (none) |
| noise-only.webm | - | noise-only | 100% | ok | (none) |
