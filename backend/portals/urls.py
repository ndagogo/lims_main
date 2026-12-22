from django.urls import path

from portals import access_views, views

urlpatterns = [
    path('patient/login/', views.patient_login, name='portal-patient-login'),
    path('patient/reset/', access_views.patient_reset, name='portal-patient-reset'),
    path('patient/reset/code/', access_views.patient_reset_code, name='portal-patient-reset-code'),
    path('patient/reset/choose/', access_views.patient_reset_choose, name='portal-patient-reset-choose'),
    path('patient/password/', access_views.patient_password_change, name='portal-patient-password-change'),
    path('patient/reset/issued/', access_views.patient_reset_issued, name='portal-patient-reset-issued'),
    path('patient/access/<str:access_token>/', views.patient_token_access, name='portal-patient-access'),
    path('patient/', views.patient_home, name='portal-patient-home'),
    path('patient/preferences/', views.patient_preferences, name='portal-patient-preferences'),
    path('patient/requests/', views.patient_request, name='portal-patient-requests'),
    path('patient/requests/<uuid:pk>/reply/', views.patient_request_reply, name='portal-patient-request-reply'),
    path('patient/receipts/<int:payment_id>/pdf/', views.patient_receipt_pdf, name='portal-patient-receipt-pdf'),
    path('patient/results/<uuid:result_id>/', views.patient_result, name='portal-patient-result'),
    path('patient/results/<uuid:result_id>/pdf/', views.patient_result_pdf, name='portal-patient-result-pdf'),
    path('patient/imaging/<uuid:report_id>/', views.patient_imaging, name='portal-patient-imaging'),
    path('patient/imaging/<uuid:report_id>/pdf/', views.patient_imaging_pdf, name='portal-patient-imaging-pdf'),
    path('physician/login/', views.physician_login, name='portal-physician-login'),
    path('physician/invite/<str:invite_token>/', views.physician_invite_accept, name='portal-physician-invite'),
    path('physician/', views.physician_home, name='portal-physician-home'),
    path('corporate/login/', views.corporate_login, name='portal-corporate-login'),
    path('corporate/', views.corporate_home, name='portal-corporate-home'),
    path('logout/', views.portal_logout, name='portal-logout'),
]
