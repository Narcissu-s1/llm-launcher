from pathlib import Path


def pytest_configure(config):
    # pytest 只创建 basetemp 的末级目录，首次检出还没有 .pytest_cache。
    (Path(config.rootpath) / ".pytest_cache").mkdir(exist_ok=True)
