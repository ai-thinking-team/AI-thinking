from django.urls import path

from . import views


app_name = 'study_notes'
urlpatterns = [
    path('', views.home, name='home'),
    path('<uuid:document_id>/', views.document, name='document'),
    path('<uuid:document_id>/generate/', views.generate, name='generate'),
    path('<uuid:document_id>/quiz/', views.quiz, name='quiz'),
    path('<uuid:document_id>/answer/', views.answer, name='answer'),
    path('<uuid:document_id>/delete/', views.delete, name='delete'),
]
