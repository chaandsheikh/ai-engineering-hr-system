# Baseline: Git state before any Stage 5+ change

Captured 2026-12-05 19:05 GMTST at commit `4238e62` (`Add ponytail skills (project only, no plugin hooks)`).

Work already present in the tree (not made by this investigation, not committed):

```text
 M horilla-hr/docker-compose.yml
 M horilla-hr/horilla/settings/base.py
 M horilla-hr/horilla/urls.py
 M horilla-hr/horilla_theme/templates/index.html
 M horilla-hr/templates/index.html
 M hr-assistant/tests/test_chat.py
?? .claude/launch.json
?? horilla-hr/ai_assistant/
?? hr-assistant/docs/
?? hr-assistant/tests/test_config.py
```

## Diff of tracked files

```diff
diff --git a/horilla-hr/docker-compose.yml b/horilla-hr/docker-compose.yml
index f544bc4..a197d9a 100644
--- a/horilla-hr/docker-compose.yml
+++ b/horilla-hr/docker-compose.yml
@@ -25,6 +25,13 @@ services:
       - DATABASE_URL=postgres://horilla_user:horilla_pass@db:5432/horilla_db
       - DB_INIT_PASSWORD=dev-init-password-change-in-production
       - REDIS_URL=redis://:horilla_pass@redis:6379/0
+      # hr-assistant (FastAPI) runs on the host, not in this stack. The secret
+      # comes from your shell or the .env beside this file; never hard-code it.
+      - AI_ASSISTANT_URL=http://host.docker.internal:8100
+      - ASSISTANT_SHARED_SECRET=${ASSISTANT_SHARED_SECRET:-}
+    extra_hosts:
+      # Makes host.docker.internal resolve on Linux too (Docker Desktop has it).
+      - "host.docker.internal:host-gateway"
     depends_on:
       db:
         condition: service_healthy
diff --git a/horilla-hr/horilla/settings/base.py b/horilla-hr/horilla/settings/base.py
index 5730dc8..8e3fee5 100644
--- a/horilla-hr/horilla/settings/base.py
+++ b/horilla-hr/horilla/settings/base.py
@@ -101,6 +101,7 @@ INSTALLED_APPS = [
     "horilla_dbtemplate",
     "horilla_tour",
     "master_import",
+    "ai_assistant",
 ]
 
 # ========================================
@@ -437,6 +438,12 @@ MESSAGE_TAGS = {
 LOGIN_URL = "/login"
 SIMPLE_HISTORY_REVERT_DISABLED = True
 
+# AI assistant (ai_assistant app). The hr-assistant FastAPI service; the bridge
+# view sends ASSISTANT_SHARED_SECRET to it and never to the browser. With the
+# secret unset, the AI button answers "not available" instead of calling out.
+AI_ASSISTANT_URL = env("AI_ASSISTANT_URL", default="http://localhost:8100")
+ASSISTANT_SHARED_SECRET = env("ASSISTANT_SHARED_SECRET", default="")
+
 DJANGO_NOTIFICATIONS_CONFIG = {
     "USE_JSONFIELD": True,
     "SOFT_DELETE": True,
diff --git a/horilla-hr/horilla/urls.py b/horilla-hr/horilla/urls.py
index 55aa0a0..b9d2f77 100644
--- a/horilla-hr/horilla/urls.py
+++ b/horilla-hr/horilla/urls.py
@@ -155,6 +155,7 @@ urlpatterns = [
     path("employee/", include("employee.urls")),
     path("master-import/", include("master_import.urls")),
     path("horilla-widget/", include("horilla_widgets.urls")),
+    path("ai-assistant/", include("ai_assistant.urls")),
     re_path(
         "^inbox/notifications/", include(notifications.urls, namespace="notifications")
     ),
diff --git a/horilla-hr/horilla_theme/templates/index.html b/horilla-hr/horilla_theme/templates/index.html
index 7ced658..a1c56be 100644
--- a/horilla-hr/horilla_theme/templates/index.html
+++ b/horilla-hr/horilla_theme/templates/index.html
@@ -406,5 +406,8 @@
                 if (b) b.click();
             });
         </script>
+        {% if request.user.is_authenticated %}
+            {% include "ai_assistant/widget.html" %}
+        {% endif %}
     </body>
 </html>
diff --git a/horilla-hr/templates/index.html b/horilla-hr/templates/index.html
index 23b0105..5151512 100644
--- a/horilla-hr/templates/index.html
+++ b/horilla-hr/templates/index.html
@@ -337,6 +337,9 @@
             }
         </script>
     {% endif %}
+    {% if request.user.is_authenticated %}
+        {% include "ai_assistant/widget.html" %}
+    {% endif %}
 </body>
 
 </html>
diff --git a/hr-assistant/tests/test_chat.py b/hr-assistant/tests/test_chat.py
index 5cf4537..d3428b6 100644
--- a/hr-assistant/tests/test_chat.py
+++ b/hr-assistant/tests/test_chat.py
@@ -6,6 +6,13 @@ def test_chat_needs_the_shared_secret(client):
     assert response.status_code == 401
 
 
+def test_chat_rejects_a_wrong_secret(client):
+    response = client.post(
+        "/v1/chat", json={"message": "hi"}, headers={"X-Assistant-Secret": "wrong"}
+    )
+    assert response.status_code == 401
+
+
 def test_chat_returns_a_fixed_reply(client):
     response = client.post(
         "/v1/chat", json={"message": "hi"}, headers={"X-Assistant-Secret": TEST_SECRET}
```

## Untracked files

```text
.claude/launch.json
horilla-hr/ai_assistant/__init__.py
horilla-hr/ai_assistant/apps.py
horilla-hr/ai_assistant/static/ai_assistant/assistant.css
horilla-hr/ai_assistant/static/ai_assistant/assistant.js
horilla-hr/ai_assistant/templates/ai_assistant/widget.html
horilla-hr/ai_assistant/tests/__init__.py
horilla-hr/ai_assistant/tests/test_ask.py
horilla-hr/ai_assistant/urls.py
horilla-hr/ai_assistant/views.py
hr-assistant/docs/BASELINE.md
hr-assistant/tests/test_config.py
```

Stage 12 compares the final tree against this file: `git diff 4238e62 -- horilla-hr` must show only the approved UI integration.
