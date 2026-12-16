"""A single synchronous request worker for the 256 MB Northflank service."""
bind = "0.0.0.0:8000"
workers = 1
worker_class = "sync"
threads = 1
timeout = 120
graceful_timeout = 30
max_requests = 500
max_requests_jitter = 50
preload_app = False
accesslog = "-"
errorlog = "-"
capture_output = True
