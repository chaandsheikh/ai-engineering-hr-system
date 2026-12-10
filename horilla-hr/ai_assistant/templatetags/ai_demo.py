"""The "?" that lists the demo sign-ins. Local demos only: it needs DEBUG and a DEMO_PASSWORD in
horilla-hr/.env, so the password is in no source file and a real deployment shows nothing."""

from django import template
from django.conf import settings

register = template.Library()

ACCOUNTS = [
    ("maya@northwind.example", "Employee, London"),
    ("aisha@northwind.example", "Part-time employee, Berlin"),
    ("ravi@northwind.example", "Employee, Bengaluru"),
    ("leo@northwind.example", "Employee, London"),
    ("jordan@northwind.example", "Manager, London"),
    ("nina@northwind.example", "Manager, London"),
    ("priya@northwind.example", "HR manager"),
    ("elena@northwind.example", "CEO, can publish policies"),
    ("sam@bluebird.example", "Another company, Bluebird"),
]


@register.inclusion_tag("ai_assistant/demo.html")
def ai_demo_accounts():
    password = getattr(settings, "DEMO_PASSWORD", "") if settings.DEBUG else ""
    return {"password": password, "accounts": ACCOUNTS if password else []}
