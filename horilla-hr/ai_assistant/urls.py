from django.urls import path

from ai_assistant import views

urlpatterns = [
    path("ask/", views.ask, name="ai-assistant-ask"),
    path("voice/", views.voice, name="ai-assistant-voice"),
    path("history/", views.history, name="ai-assistant-history"),
]
