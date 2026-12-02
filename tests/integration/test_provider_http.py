import socket
import threading
import time

import uvicorn

from app.providers.client import MockProviderClient
from mock_services.config import MockSettings
from mock_services.main import create_app


def test_real_loopback_http_client_and_provider_ledger(mock_data):
    store, request, path = mock_data
    settings = MockSettings(_env_file=None, state_path=path)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(settings),
            log_config=None,
            access_log=False,
            lifespan="off",
            timeout_graceful_shutdown=2,
        )
    )
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 5
        while not server.started:
            assert thread.is_alive() and time.monotonic() < deadline, (
                "Mock HTTP server failed to start"
            )
            time.sleep(0.01)
        with MockProviderClient(base_url=f"http://127.0.0.1:{port}", timeout_seconds=5) as client:
            result = client.refund(request)
            assert client.refund(request) == result
            assert client.lookup_refund(request) == result
            assert (
                client.get_shipment(request.tenant_id, request.order_id).order_id
                == request.order_id
            )
        assert store.refund_count() == 1
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        listener.close()
        assert not thread.is_alive(), "Mock server did not shut down"
