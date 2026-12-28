"""Standard logging configuration; the owner collects the worker's stderr."""

import logging


def configure_logging(level):
    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s pid=%(process)d "
            "request_id=%(request_id)s task_id=%(task_id)s run_id=%(run_id)s %(message)s",
            defaults={"request_id": "-", "task_id": "-", "run_id": "-"},
        )
    )
    logging.basicConfig(level=level, handlers=[handler], force=True)


def job_logger(name, request):
    return logging.LoggerAdapter(
        logging.getLogger(name),
        {
            "request_id": request.request_id,
            "task_id": request.task_id,
            "run_id": request.run_id,
        },
    )
