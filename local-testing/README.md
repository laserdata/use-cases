# Local testing with Testcontainers

Test a Python application against a real [Apache Iggy](https://iggy.apache.org) server. `IggyContainer`
starts one in Docker for a test and gives you a connection string for the Python SDK:

```python
from iggy_container import IggyContainer
from apache_iggy import IggyClient

with IggyContainer() as iggy:
    client = IggyClient.from_connection_string(iggy.get_connection_string())
    await client.connect()
```

Testcontainers for Python doesn't include an Iggy module yet, so copy `iggy_container.py` into your
test helpers.

## Run it

Needs Docker and Python 3.11 or later.

```bash
pip install -r requirements.txt
python iggy_example.py     # sends three messages and reads them back
pytest                     # the module's own tests
```

## Files

| File | What it does |
|---|---|
| `iggy_container.py` | The `IggyContainer` class |
| `iggy_example.py` | Produces and consumes against a container |
| `test_iggy.py` | Checks the connection details and a produce-then-consume round trip |

## Things to know

- The container runs `apache/iggy:0.10.0` by default. Pass `image` to use another.
- The server uses `io_uring`, which Docker's default seccomp profile blocks. The container starts with
  `seccomp:unconfined`, `SYS_NICE` and an unlimited `memlock`.
- The root username and password are both `iggy` unless you pass `username` and `password`.

## License

Apache License 2.0.
