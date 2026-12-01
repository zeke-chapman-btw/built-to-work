from django.urls import path

from . import views

app_name = "insights"
urlpatterns = [
    path("insights/", views.insights, name="insights"),
    path("insights/job-market/share/", views.market_share, name="market-share"),
    path("insights/spend/", views.spend, name="spend"),
    path("insights/spend/<int:pk>/delete/", views.spend_delete, name="spend-delete"),
    path("insights/spend/upload/<str:batch>/undo/", views.spend_undo_upload, name="spend-undo"),
    path("settings/insights/", views.rules, name="rules"),
]
