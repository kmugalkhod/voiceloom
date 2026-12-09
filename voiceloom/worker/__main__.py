"""`python -m voiceloom.worker` / `voiceloom-worker`: run the job worker."""

from __future__ import annotations

import logging

from voiceloom.config import Settings, data_dir


def main() -> None:
    settings = Settings()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    data_dir(settings)

    from voiceloom.queue.sqlite import SqliteJobQueue
    from voiceloom.store.blobs import LocalBlobStore
    from voiceloom.store.sqlite import SqliteMetadataStore
    from voiceloom.worker.runner import Worker

    store = SqliteMetadataStore(settings.db_path)
    store.init_schema()
    worker = Worker(settings, store, LocalBlobStore(settings.blobs_dir), SqliteJobQueue(store))
    worker.install_signal_handlers()
    try:
        worker.run()
    finally:
        store.close()


if __name__ == "__main__":
    main()
