# Requirement Trace (TRACE) — Voice Code

**SDD template version:** 2

## Terms

None.

## 1. Requirements

| Requirement | Container | Component | Module |
| --- | --- | --- | --- |
| REQ-001 | gustav_voice_code | voice_client | `components/voice_client/config/languages.yaml` |
| REQ-001 | gustav_voice_code | voice_client | `components/voice_client/src/gustav_voice_code_voice_client/languages.py` |
| REQ-005 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-006 | gustav_voice_code | shared API | `components/voice_client/src/gustav_voice_code_voice_client/shared.py` |
| REQ-006 | gustav_voice_code | engines | `components/voice_client/src/gustav_voice_code_voice_client/engines.py` |
| REQ-006 | gustav_voice_code | multilingual | `components/voice_client/src/gustav_voice_code_voice_client/multilingual.py` |
| REQ-006 | gustav_voice_code | front end start | `components/discord_bot/src/gustav_voice_code_discord_bot/frontend.py` |
| REQ-007 | gustav_voice_code | transcriber | `components/voice_client/src/gustav_voice_code_voice_client/transcriber.py` |
| REQ-010 | gustav_voice_code | conversation API | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-010 | gustav_voice_code | user_settings | `components/voice_client/src/gustav_voice_code_voice_client/user_settings.py` |
| REQ-011 | gustav_voice_code | bot | `components/discord_bot/src/gustav_voice_code_discord_bot/bot.py` |
| REQ-012 | gustav_voice_code | bot | `components/discord_bot/src/gustav_voice_code_discord_bot/bot.py` |
| REQ-200 | gustav_voice_code | bot | `components/discord_bot/src/gustav_voice_code_discord_bot/bot.py` |
| REQ-013 | gustav_voice_code | bot | `components/discord_bot/src/gustav_voice_code_discord_bot/bot.py` |
| REQ-013 | gustav_voice_code | settings | `components/discord_bot/src/gustav_voice_code_discord_bot/settings.py` |
| REQ-014 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-014 | gustav_voice_code | bot | `components/discord_bot/src/gustav_voice_code_discord_bot/bot.py` |
| REQ-014 | gustav_voice_code | audio in | `components/livekit_bot/src/gustav_voice_code_livekit_bot/connection.py` |
| REQ-015 | gustav_voice_code | segmenter | `components/voice_client/src/gustav_voice_code_voice_client/segmenter.py` |
| REQ-016 | gustav_voice_code | engines | `components/voice_client/src/gustav_voice_code_voice_client/engines.py` |
| REQ-016 | gustav_voice_code | segmenter | `components/voice_client/src/gustav_voice_code_voice_client/segmenter.py` |
| REQ-020 | gustav_voice_code | transcriber | `components/voice_client/src/gustav_voice_code_voice_client/transcriber.py` |
| REQ-020 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-022 | gustav_voice_code | transcriber | `components/voice_client/src/gustav_voice_code_voice_client/transcriber.py` |
| REQ-022 | gustav_voice_code | voice_client | `components/voice_client/src/gustav_voice_code_voice_client/languages.py` |
| REQ-022 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-022 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/context_terms.py` |
| REQ-023 | gustav_voice_code | transcriber | `components/voice_client/src/gustav_voice_code_voice_client/transcriber.py` |
| REQ-161 | gustav_voice_code | voice_client | `components/voice_client/src/gustav_voice_code_voice_client/filters.py` |
| REQ-161 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-143 | gustav_voice_code | owner check | TRACE-OI-01 |
| REQ-145 | gustav_voice_code | segmenter | TRACE-OI-02 |
| REQ-021 | gustav_voice_code | guard | `components/voice_client/src/gustav_voice_code_voice_client/guard.py` |
| REQ-021 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-021 | gustav_voice_code | user_settings | `components/voice_client/src/gustav_voice_code_voice_client/user_settings.py` |
| REQ-208 | gustav_voice_code | bot | `components/discord_bot/src/gustav_voice_code_discord_bot/bot.py` |
| REQ-208 | gustav_voice_code | settings | `components/discord_bot/src/gustav_voice_code_discord_bot/settings.py` |
| REQ-208 | gustav_voice_code | conversation API | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-025 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-027 | gustav_voice_code | agent selection | `components/voice_client/src/gustav_voice_code_voice_client/agent_client.py` |
| REQ-027 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-029 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-030 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-032 | gustav_voice_code | sounds | `components/voice_client/src/gustav_voice_code_voice_client/sounds.py` |
| REQ-033 | gustav_voice_code | feedback | `components/voice_client/src/gustav_voice_code_voice_client/feedback.py` |
| REQ-033 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-033 | gustav_voice_code | output channels | `components/voice_client/src/gustav_voice_code_voice_client/outputs.py` |
| REQ-034 | gustav_voice_code | feedback | `components/voice_client/src/gustav_voice_code_voice_client/feedback.py` |
| REQ-154 | gustav_voice_code | multilingual | `components/voice_client/src/gustav_voice_code_voice_client/multilingual.py` |
| REQ-154 | gustav_voice_code | engines | `components/voice_client/src/gustav_voice_code_voice_client/engines.py` |
| REQ-154 | gustav_voice_code | speech | `components/voice_client/src/gustav_voice_code_voice_client/speech.py` |
| REQ-206 | gustav_voice_code | voice_client | `components/voice_client/src/gustav_voice_code_voice_client/languages.py` |
| REQ-206 | gustav_voice_code | voice_client | `components/voice_client/config/languages.yaml` |
| REQ-206 | gustav_voice_code | user_settings | `components/voice_client/src/gustav_voice_code_voice_client/user_settings.py` |
| REQ-206 | gustav_voice_code | engines | `components/voice_client/src/gustav_voice_code_voice_client/engines.py` |
| REQ-206 | gustav_voice_code | speech | `components/voice_client/src/gustav_voice_code_voice_client/speech.py` |
| REQ-197 | gustav_voice_code | speech filters | `components/voice_client/src/gustav_voice_code_voice_client/speech_filters` |
| REQ-197 | gustav_voice_code | speech filters | `components/voice_client/src/gustav_voice_code_voice_client/spoken_text.py` |
| REQ-197 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-197 | gustav_voice_code | shared API | `components/voice_client/src/gustav_voice_code_voice_client/shared.py` |
| REQ-198 | gustav_voice_code | timing | `components/voice_client/src/gustav_voice_code_voice_client/timing.py` |
| REQ-198 | gustav_voice_code | engines | `components/voice_client/src/gustav_voice_code_voice_client/engines.py` |
| REQ-198 | gustav_voice_code | feedback | `components/voice_client/src/gustav_voice_code_voice_client/feedback.py` |
| REQ-198 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-198 | gustav_voice_code | history store | `components/voice_client/src/gustav_voice_code_voice_client/history.py` |
| REQ-037 | gustav_voice_code | feedback | `components/voice_client/src/gustav_voice_code_voice_client/feedback.py` |
| REQ-037 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-042 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-044 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-044 | gustav_voice_code | voice_client | `components/voice_client/config/languages.yaml` |
| REQ-045 | gustav_voice_code | bot | `components/discord_bot/src/gustav_voice_code_discord_bot/bot.py` |
| REQ-045 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-045 | gustav_voice_code | agent selection | `components/voice_client/src/gustav_voice_code_voice_client/agent_client.py` |
| REQ-050 | gustav_voice_code | bot | `components/discord_bot/src/gustav_voice_code_discord_bot/bot.py` |
| REQ-050 | gustav_voice_code | logchannel | `components/discord_bot/src/gustav_voice_code_discord_bot/logchannel.py` |
| REQ-052 | gustav_voice_code | bot | `components/discord_bot/src/gustav_voice_code_discord_bot/bot.py` |
| REQ-053 | gustav_voice_code | bot | `components/discord_bot/src/gustav_voice_code_discord_bot/bot.py` |
| REQ-053 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-139 | gustav_voice_code | bot | `components/discord_bot/src/gustav_voice_code_discord_bot/bot.py` |
| REQ-054 | gustav_voice_code | bot | `components/discord_bot/src/gustav_voice_code_discord_bot/bot.py` |
| REQ-055 | gustav_voice_code | menus | `components/discord_bot/src/gustav_voice_code_discord_bot/menus.py` |
| REQ-057 | gustav_voice_code | commands | `components/voice_client/src/gustav_voice_code_voice_client/commands.py` |
| REQ-057 | gustav_voice_code | shared API | `components/voice_client/src/gustav_voice_code_voice_client/shared.py` |
| REQ-057 | gustav_voice_code | conversation API | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-061 | gustav_voice_code | console | `components/admin_console/src/gustav_voice_code_admin_console/console.py` |
| REQ-061 | gustav_voice_code | process | `components/process/src/gustav_voice_code_process/start.py` |
| REQ-153 | gustav_voice_code | console | `components/admin_console/src/gustav_voice_code_admin_console/console.py` |
| REQ-153 | gustav_voice_code | broker link | `components/voice_client/src/gustav_voice_code_voice_client/agent_client.py` |
| REQ-063 | gustav_voice_code | agent selection | `components/voice_client/src/gustav_voice_code_voice_client/agent_client.py` |
| REQ-064 | gustav_voice_code | console | `components/admin_console/src/gustav_voice_code_admin_console/console.py` |
| REQ-064 | gustav_voice_code | values | `components/admin_console/src/gustav_voice_code_admin_console/values.py` |
| REQ-064 | gustav_voice_code | logs | `components/voice_client/src/gustav_voice_code_voice_client/logs.py` |
| REQ-065 | gustav_voice_code | console | `components/admin_console/src/gustav_voice_code_admin_console/console.py` |
| REQ-065 | gustav_voice_code | values | `components/admin_console/src/gustav_voice_code_admin_console/values.py` |
| REQ-065 | gustav_voice_code | config | `components/voice_client/src/gustav_voice_code_voice_client/config.py` |
| REQ-065 | gustav_voice_code | settings | `components/voice_client/src/gustav_voice_code_voice_client/settings.py` |
| REQ-066 | gustav_voice_code | console | `components/admin_console/src/gustav_voice_code_admin_console/console.py` |
| REQ-066 | gustav_voice_code | broker link | `components/voice_client/src/gustav_voice_code_voice_client/agent_client.py` |
| REQ-068 | gustav_voice_code | console | `components/admin_console/src/gustav_voice_code_admin_console/console.py` |
| REQ-068 | gustav_voice_code | commands | `components/voice_client/src/gustav_voice_code_voice_client/commands.py` |
| REQ-205 | gustav_voice_code | console | `components/admin_console/src/gustav_voice_code_admin_console/console.py` |
| REQ-205 | gustav_voice_code | sessions | `components/admin_console/src/gustav_voice_code_admin_console/sessions.py` |
| REQ-205 | gustav_voice_code | web server | `components/web/src/gustav_voice_code_web/server.py` |
| REQ-069 | host | — | `compose.yaml` |
| REQ-152 | host | — | `compose.yaml` |
| REQ-074 | host | — | `compose.yaml` |
| REQ-074 | host | — | `prepare.sh` |
| REQ-074 | host | — | `.github/workflows/release-image.yml` |
| REQ-076 | gustav_voice_code | — | — |
| REQ-077 | gustav_voice_code | downloader | `components/voice_client/src/gustav_voice_code_voice_client/downloader.py` |
| REQ-077 | gustav_voice_code | plan | `components/voice_client/src/gustav_voice_code_voice_client/plan.py` |
| REQ-082 | gustav_voice_code | logs | `components/voice_client/src/gustav_voice_code_voice_client/logs.py` |
| REQ-083 | gustav_voice_code | logs | `components/voice_client/src/gustav_voice_code_voice_client/logs.py` |
| REQ-084 | gustav_voice_code | voice_client | — |
| REQ-084 | gustav_voice_code | discord_bot | — |
| REQ-084 | gustav_voice_code | livekit_bot | — |
| REQ-085 | gustav_voice_code | voice_client | — |
| REQ-085 | gustav_voice_code | discord_bot | — |
| REQ-085 | gustav_voice_code | livekit_bot | — |
| REQ-086 | gustav_voice_code | process | `components/process/src/gustav_voice_code_process/start.py` |
| REQ-087 | gustav_voice_code | logchannel | `components/discord_bot/src/gustav_voice_code_discord_bot/logchannel.py` |
| REQ-087 | gustav_voice_code | bot | `components/discord_bot/src/gustav_voice_code_discord_bot/bot.py` |
| REQ-087 | gustav_voice_code | logs | `components/voice_client/src/gustav_voice_code_voice_client/logs.py` |
| REQ-087 | gustav_voice_code | gitinfo | `components/voice_client/src/gustav_voice_code_voice_client/gitinfo.py` |
| REQ-087 | gustav_voice_code | process | `components/process/src/gustav_voice_code_process/start.py` |
| REQ-092 | gustav_voice_code | logs | `components/voice_client/src/gustav_voice_code_voice_client/logs.py` |
| REQ-093 | gustav_voice_code | bot | `components/discord_bot/src/gustav_voice_code_discord_bot/bot.py` |
| REQ-093 | gustav_voice_code | — | TRACE-OI-03 |
| REQ-101 | gustav_voice_code | config | `components/voice_client/src/gustav_voice_code_voice_client/config.py` |
| REQ-101 | gustav_voice_code | settings | `components/voice_client/src/gustav_voice_code_voice_client/settings.py` |
| REQ-101 | gustav_voice_code | process | `components/process/src/gustav_voice_code_process/settings.py` |
| REQ-101 | gustav_voice_code | web | `components/web/src/gustav_voice_code_web/settings.py` |
| REQ-101 | gustav_voice_code | admin_console | `components/admin_console/src/gustav_voice_code_admin_console/settings.py` |
| REQ-101 | gustav_voice_code | discord_bot | `components/discord_bot/src/gustav_voice_code_discord_bot/settings.py` |
| REQ-101 | gustav_voice_code | livekit_bot | `components/livekit_bot/src/gustav_voice_code_livekit_bot/settings.py` |
| REQ-102 | gustav_voice_code | shared API | `components/voice_client/src/gustav_voice_code_voice_client/client.py` |
| REQ-102 | gustav_voice_code | config | `components/voice_client/src/gustav_voice_code_voice_client/config.py` |
| REQ-103 | gustav_voice_code | config | `components/voice_client/src/gustav_voice_code_voice_client/config.py` |
| REQ-103 | gustav_voice_code | values | `components/admin_console/src/gustav_voice_code_admin_console/values.py` |
| REQ-105 | gustav_voice_code | config | `components/voice_client/src/gustav_voice_code_voice_client/config.py` |
| REQ-104 | gustav_voice_code | credentials | `components/voice_client/src/gustav_voice_code_voice_client/credentials.py` |
| REQ-104 | gustav_voice_code | process | `components/process/src/gustav_voice_code_process/start.py` |
| REQ-104 | gustav_voice_code | shared API | `components/voice_client/src/gustav_voice_code_voice_client/client.py` |
| REQ-199 | gustav_voice_code | — | — |
| REQ-155 | gustav_voice_code | recording | `components/voice_client/src/gustav_voice_code_voice_client/recording.py` |
| REQ-155 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-156 | gustav_voice_code | recording | `components/voice_client/src/gustav_voice_code_voice_client/recording.py` |
| REQ-156 | gustav_voice_code | settings | `components/voice_client/src/gustav_voice_code_voice_client/settings.py` |
| REQ-156 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-157 | gustav_voice_code | recording | `components/voice_client/src/gustav_voice_code_voice_client/recording.py` |
| REQ-157 | gustav_voice_code | shared API | `components/voice_client/src/gustav_voice_code_voice_client/client.py` |
| REQ-158 | gustav_voice_code | recording | `components/voice_client/src/gustav_voice_code_voice_client/recording.py` |
| REQ-158 | host | — | `compose.yaml` |
| REQ-138 | gustav_voice_code | bot | `components/discord_bot/src/gustav_voice_code_discord_bot/bot.py` |
| REQ-138 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-140 | gustav_voice_code | agent selection | `components/voice_client/src/gustav_voice_code_voice_client/agent_client.py` |
| REQ-140 | gustav_voice_code | state | `components/voice_client/src/gustav_voice_code_voice_client/state.py` |
| REQ-140 | gustav_voice_code | user_settings | `components/voice_client/src/gustav_voice_code_voice_client/user_settings.py` |
| REQ-141 | gustav_voice_code | commands | `components/voice_client/src/gustav_voice_code_voice_client/commands.py` |
| REQ-141 | gustav_voice_code | agent selection | `components/voice_client/src/gustav_voice_code_voice_client/agent_client.py` |
| REQ-142 | gustav_voice_code | agent selection | `components/voice_client/src/gustav_voice_code_voice_client/agent_client.py` |
| REQ-142 | gustav_voice_code | shared API | `components/voice_client/src/gustav_voice_code_voice_client/client.py` |
| REQ-142 | gustav_voice_code | state | `components/voice_client/src/gustav_voice_code_voice_client/state.py` |
| REQ-142 | gustav_voice_code | user_settings | `components/voice_client/src/gustav_voice_code_voice_client/user_settings.py` |
| REQ-159 | gustav_voice_code | agent selection | `components/voice_client/src/gustav_voice_code_voice_client/agent_client.py` |
| REQ-159 | gustav_voice_code | voice_client | `components/voice_client/config/config.yaml` |
| REQ-194 | gustav_voice_code | agent selection | `components/voice_client/src/gustav_voice_code_voice_client/agent_client.py` |
| REQ-194 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-194 | gustav_voice_code | feedback | `components/voice_client/src/gustav_voice_code_voice_client/feedback.py` |
| REQ-194 | gustav_voice_code | bot | `components/discord_bot/src/gustav_voice_code_discord_bot/bot.py` |
| REQ-160 | gustav_voice_code | agent selection | `components/voice_client/src/gustav_voice_code_voice_client/agent_client.py` |
| REQ-160 | gustav_voice_code | commands | `components/voice_client/src/gustav_voice_code_voice_client/commands.py` |
| REQ-188 | gustav_voice_code | commands | `components/voice_client/src/gustav_voice_code_voice_client/commands.py` |
| REQ-188 | gustav_voice_code | broker link | `components/voice_client/src/gustav_voice_code_voice_client/agent_client.py` |
| REQ-188 | gustav_voice_code | agent selection | `components/voice_client/src/gustav_voice_code_voice_client/agent_client.py` |
| REQ-189 | gustav_voice_code | commands | `components/voice_client/src/gustav_voice_code_voice_client/commands.py` |
| REQ-189 | gustav_voice_code | agent selection | `components/voice_client/src/gustav_voice_code_voice_client/agent_client.py` |
| REQ-196 | gustav_voice_code | commands | `components/voice_client/src/gustav_voice_code_voice_client/commands.py` |
| REQ-196 | gustav_voice_code | broker link | `components/voice_client/src/gustav_voice_code_voice_client/agent_client.py` |
| REQ-196 | gustav_voice_code | agent selection | `components/voice_client/src/gustav_voice_code_voice_client/agent_client.py` |
| REQ-162 | gustav_voice_code | shared API | `components/voice_client/src/gustav_voice_code_voice_client/client.py` |
| REQ-162 | gustav_voice_code | conversation API | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-163 | gustav_voice_code | shared API | `components/voice_client/src/gustav_voice_code_voice_client/client.py` |
| REQ-163 | gustav_voice_code | state | `components/voice_client/src/gustav_voice_code_voice_client/state.py` |
| REQ-164 | gustav_voice_code | conversation API | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-164 | gustav_voice_code | shared API | `components/voice_client/src/gustav_voice_code_voice_client/client.py` |
| REQ-165 | gustav_voice_code | bot | `components/discord_bot/src/gustav_voice_code_discord_bot/bot.py` |
| REQ-166 | gustav_voice_code | process | `components/process/src/gustav_voice_code_process/start.py` |
| REQ-166 | gustav_voice_code | process | `components/process/src/gustav_voice_code_process/settings.py` |
| REQ-166 | gustav_voice_code | front end start | `components/discord_bot/src/gustav_voice_code_discord_bot/frontend.py` |
| REQ-167 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-190 | gustav_voice_code | feedback | `components/voice_client/src/gustav_voice_code_voice_client/feedback.py` |
| REQ-190 | gustav_voice_code | conversation API | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-192 | gustav_voice_code | conversation API | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-192 | gustav_voice_code | feedback | `components/voice_client/src/gustav_voice_code_voice_client/feedback.py` |
| REQ-168 | gustav_voice_code | users | `components/voice_client/src/gustav_voice_code_voice_client/users.py` |
| REQ-168 | gustav_voice_code | users | `components/voice_client/src/gustav_voice_code_voice_client/accounts.py` |
| REQ-168 | gustav_voice_code | database | `components/voice_client/src/gustav_voice_code_voice_client/database.py` |
| REQ-168 | gustav_voice_code | database | `components/voice_client/src/gustav_voice_code_voice_client/schema.py` |
| REQ-201 | gustav_voice_code | users | `components/voice_client/src/gustav_voice_code_voice_client/users.py` |
| REQ-201 | gustav_voice_code | users | `components/voice_client/src/gustav_voice_code_voice_client/passwords.py` |
| REQ-202 | gustav_voice_code | user_settings | `components/voice_client/src/gustav_voice_code_voice_client/user_settings.py` |
| REQ-202 | gustav_voice_code | commands | `components/voice_client/src/gustav_voice_code_voice_client/commands.py` |
| REQ-203 | gustav_voice_code | users | `components/voice_client/src/gustav_voice_code_voice_client/users.py` |
| REQ-203 | gustav_voice_code | shared API | `components/voice_client/src/gustav_voice_code_voice_client/client.py` |
| REQ-203 | gustav_voice_code | conversation API | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-203 | gustav_voice_code | bot | `components/discord_bot/src/gustav_voice_code_discord_bot/bot.py` |
| REQ-203 | gustav_voice_code | login endpoint | `components/livekit_bot/src/gustav_voice_code_livekit_bot/login.py` |
| REQ-203 | gustav_voice_code | presence and Hello | `components/livekit_bot/src/gustav_voice_code_livekit_bot/connection.py` |
| REQ-204 | gustav_voice_code | users | `components/voice_client/src/gustav_voice_code_voice_client/users.py` |
| REQ-204 | gustav_voice_code | shared API | `components/voice_client/src/gustav_voice_code_voice_client/client.py` |
| REQ-204 | gustav_voice_code | broker link | `components/voice_client/src/gustav_voice_code_voice_client/agent_client.py` |
| REQ-204 | gustav_voice_code | recording | `components/voice_client/src/gustav_voice_code_voice_client/recording.py` |
| REQ-204 | gustav_voice_code | console | `components/admin_console/src/gustav_voice_code_admin_console/console.py` |
| REQ-169 | gustav_voice_code | login endpoint | `components/livekit_bot/src/gustav_voice_code_livekit_bot/login.py` |
| REQ-169 | gustav_voice_code | token maker | `components/livekit_bot/src/gustav_voice_code_livekit_bot/tokens.py` |
| REQ-170 | gustav_voice_code | login limit | `components/web/src/gustav_voice_code_web/login_limit.py` |
| REQ-170 | gustav_voice_code | login path | `components/web/src/gustav_voice_code_web/logins.py` |
| REQ-170 | gustav_voice_code | users | `components/voice_client/src/gustav_voice_code_voice_client/users.py` |
| REQ-170 | gustav_voice_code | client address | `components/web/src/gustav_voice_code_web/addresses.py` |
| REQ-170 | gustav_voice_code | web server | `components/web/src/gustav_voice_code_web/server.py` |
| REQ-170 | gustav_voice_code | login endpoint | `components/livekit_bot/src/gustav_voice_code_livekit_bot/login.py` |
| REQ-171 | gustav_voice_code | room link | `components/livekit_bot/src/gustav_voice_code_livekit_bot/rooms.py` |
| REQ-172 | gustav_voice_code | presence and Hello | `components/livekit_bot/src/gustav_voice_code_livekit_bot/connection.py` |
| REQ-173 | gustav_voice_code | audio in | `components/livekit_bot/src/gustav_voice_code_livekit_bot/connection.py` |
| REQ-173 | gustav_voice_code | audio in | `components/livekit_bot/src/gustav_voice_code_livekit_bot/livekit_sdk.py` |
| REQ-174 | gustav_voice_code | audio out | `components/livekit_bot/src/gustav_voice_code_livekit_bot/connection.py` |
| REQ-174 | gustav_voice_code | audio out | `components/livekit_bot/src/gustav_voice_code_livekit_bot/livekit_sdk.py` |
| REQ-175 | gustav_voice_code | audio in | `components/livekit_bot/src/gustav_voice_code_livekit_bot/connection.py` |
| REQ-175 | gustav_voice_code | audio in | `components/livekit_bot/src/gustav_voice_code_livekit_bot/livekit_sdk.py` |
| REQ-176 | gustav_voice_code | content sender | `components/livekit_bot/src/gustav_voice_code_livekit_bot/connection.py` |
| REQ-176 | gustav_voice_code | content sender | `components/livekit_bot/src/gustav_voice_code_livekit_bot/messages.py` |
| REQ-177 | gustav_voice_code | requests | `components/livekit_bot/src/gustav_voice_code_livekit_bot/connection.py` |
| REQ-177 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-178 | gustav_voice_code | commands | `components/voice_client/src/gustav_voice_code_voice_client/commands.py` |
| REQ-178 | gustav_voice_code | menus | `components/discord_bot/src/gustav_voice_code_discord_bot/menus.py` |
| REQ-178 | gustav_voice_code | requests | `components/livekit_bot/src/gustav_voice_code_livekit_bot/connection.py` |
| REQ-207 | gustav_voice_code | requests | `components/livekit_bot/src/gustav_voice_code_livekit_bot/connection.py` |
| REQ-207 | gustav_voice_code | requests | `components/livekit_bot/src/gustav_voice_code_livekit_bot/messages.py` |
| REQ-209 | gustav_voice_code | server restart | `components/livekit_bot/src/gustav_voice_code_livekit_bot/server_restart.py` |
| REQ-209 | gustav_voice_code | server restart | `components/livekit_bot/src/gustav_voice_code_livekit_bot/addresses.py` |
| REQ-209 | gustav_voice_code | room link | `components/livekit_bot/src/gustav_voice_code_livekit_bot/rooms.py` |
| REQ-209 | gustav_voice_code | room server | `components/livekit_bot/src/gustav_voice_code_livekit_bot/livekit_sdk.py` |
| REQ-209 | gustav_voice_code | front end start | `components/livekit_bot/src/gustav_voice_code_livekit_bot/frontend.py` |
| REQ-191 | gustav_voice_code | presence and Hello | `components/livekit_bot/src/gustav_voice_code_livekit_bot/connection.py` |
| REQ-191 | gustav_voice_code | presence and Hello | `components/livekit_bot/src/gustav_voice_code_livekit_bot/messages.py` |
| REQ-195 | gustav_voice_code | presence and Hello | `components/livekit_bot/src/gustav_voice_code_livekit_bot/connection.py` |
| REQ-195 | gustav_voice_code | presence and Hello | `components/livekit_bot/src/gustav_voice_code_livekit_bot/messages.py` |
| REQ-195 | gustav_voice_code | conversation API | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-193 | gustav_voice_code | requests | `components/livekit_bot/src/gustav_voice_code_livekit_bot/connection.py` |
| REQ-193 | gustav_voice_code | requests | `components/livekit_bot/src/gustav_voice_code_livekit_bot/messages.py` |
| REQ-183 | gustav_voice_code | history store | `components/voice_client/src/gustav_voice_code_voice_client/history.py` |
| REQ-183 | gustav_voice_code | database | `components/voice_client/src/gustav_voice_code_voice_client/database.py` |
| REQ-183 | gustav_voice_code | pipeline | `components/voice_client/src/gustav_voice_code_voice_client/conversation.py` |
| REQ-184 | gustav_voice_code | history reader | `components/livekit_bot/src/gustav_voice_code_livekit_bot/connection.py` |
| REQ-184 | gustav_voice_code | history store | `components/voice_client/src/gustav_voice_code_voice_client/history.py` |
| REQ-185 | gustav_voice_code | shared API | `components/voice_client/src/gustav_voice_code_voice_client/client.py` |
| REQ-185 | gustav_voice_code | history store | `components/voice_client/src/gustav_voice_code_voice_client/history.py` |
| REQ-187 | gustav_voice_code | room link | `components/livekit_bot/src/gustav_voice_code_livekit_bot/rooms.py` |
| REQ-187 | gustav_voice_code | login endpoint | `components/livekit_bot/src/gustav_voice_code_livekit_bot/login.py` |
| REQ-187 | gustav_voice_code | room server | `components/livekit_bot/src/gustav_voice_code_livekit_bot/livekit_sdk.py` |
| REQ-187 | gustav_voice_code | presence and Hello | `components/livekit_bot/src/gustav_voice_code_livekit_bot/connection.py` |
| UI-01 | gustav_voice_code | bot | `components/discord_bot/src/gustav_voice_code_discord_bot/bot.py` |
| UI-01 | gustav_voice_code | livekit_bot | — |
| UI-02 | gustav_voice_code | commands | `components/voice_client/src/gustav_voice_code_voice_client/commands.py` |
| UI-02 | gustav_voice_code | menus | `components/discord_bot/src/gustav_voice_code_discord_bot/menus.py` |
| UI-02 | gustav_voice_code | requests | `components/livekit_bot/src/gustav_voice_code_livekit_bot/connection.py` |
| UI-03 | gustav_voice_code | logchannel | `components/discord_bot/src/gustav_voice_code_discord_bot/logchannel.py` |
| UI-03 | gustav_voice_code | bot | `components/discord_bot/src/gustav_voice_code_discord_bot/bot.py` |
| UI-05 | gustav_voice_code | console | `components/admin_console/src/gustav_voice_code_admin_console/console.py` |
| UI-05 | gustav_voice_code | console | `components/admin_console/src/gustav_voice_code_admin_console/templates` |
| UI-05 | gustav_voice_code | console | `components/admin_console/src/gustav_voice_code_admin_console/static` |

## 2. Open issues

- **TRACE-OI-01** — [#16](https://github.com/npstash/gustav_voice_code/issues/16): REQ-143 has no implementation in the code. The row gives the component of the design.
- **TRACE-OI-02** — [#61](https://github.com/npstash/gustav_voice_code/issues/61): the selection of REQ-145 has no implementation in the code. The code has one segmenter.
- **TRACE-OI-03** — [#62](https://github.com/npstash/gustav_voice_code/issues/62): the health line of REQ-093 for each conversation and for livekit_bot has no implementation in the code. The row with a file gives the health line of discord_bot.
