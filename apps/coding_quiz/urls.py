from django.urls import path

from . import views

app_name = 'coding_quiz'

urlpatterns = [
    path('', views.home, name='home'),
    path('groups/<slug:group_id>/', views.group, name='group'),
    path('exercises/<slug:problem_id>/', views.exercise, name='exercise'),
    path('exercises/<slug:problem_id>/submit/', views.submit, name='submit'),
    path('exercises/<slug:problem_id>/coach/', views.ask_coach, name='coach'),
    path('exercises/<slug:problem_id>/explain/', views.explain, name='explain'),
    path('exercises/<slug:problem_id>/best/', views.best_submissions, name='best'),
    path('submissions/', views.submission_list, name='submissions'),
    path('submissions/<int:submission_id>/', views.submission_detail, name='submission'),
    path('ranking/', views.ranking_list, name='ranking'),
]
