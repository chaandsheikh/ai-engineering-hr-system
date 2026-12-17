from django.urls import path

from ai_assistant import mcp_views, views

urlpatterns = [
    path("ask/", views.ask, name="ai-assistant-ask"),
    path("voice/", views.voice, name="ai-assistant-voice"),
    path("history/", views.history, name="ai-assistant-history"),
    path("actions/", views.actions, name="ai-assistant-actions"),
    path("actions/<uuid:thread>/", views.action_answer, name="ai-assistant-action-answer"),
    path("mcp/authorize/", mcp_views.authorize, name="ai-assistant-mcp-authorize"),
    path("mcp/confirm/<uuid:thread>/", mcp_views.confirm, name="ai-assistant-mcp-confirm"),
    path("policies/", views.policies_page, name="ai-assistant-policies"),
    path("policies/access/", views.policies_access, name="ai-assistant-policies-access"),
    path("policies/api/", views.policies_api, name="ai-assistant-policies-api"),
    path("policies/api/<uuid:document>/", views.policy_api, name="ai-assistant-policy-api"),
    path(
        "policies/api/<uuid:document>/<str:action>/",
        views.policy_action,
        name="ai-assistant-policy-action",
    ),
]
