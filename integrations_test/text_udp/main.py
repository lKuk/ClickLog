import os
import platform
import shutil
import socket
import time
import psutil

# Настройки подключения и формата
TARGET_IP = "127.0.0.1"
TARGET_PORT = 5005
DELIMITER = "|"
DISK_DRIVE = "C:\\"
SEND_INTERVAL = 5  # Интервал отправки в секундах


def bytes_to_gb(bytes_val: int) -> float:
    """Переводит байты в гигабайты с округлением до 2 знаков."""
    return round(bytes_val / (1024**3), 2)


def get_system_metrics() -> list[str]:
    """Собирает данные об ОС Windows, а также метрики CPU, RAM и HDD."""
    uname = platform.uname()

    # Эта строка сама делает паузу на 1 секунду для замера CPU
    cpu_load = psutil.cpu_percent(interval=1)
    cpu_cores = psutil.cpu_count(logical=True)

    ram = psutil.virtual_memory()
    ram_total = bytes_to_gb(ram.total)
    ram_used = bytes_to_gb(ram.used)

    disk = shutil.disk_usage(DISK_DRIVE)
    disk_total = bytes_to_gb(disk.total)
    disk_used = bytes_to_gb(disk.used)
    disk_free = bytes_to_gb(disk.free)

    return [
        f"Host={uname.node}",
        f"OS={uname.system} {uname.release}",
        f"Build={uname.version}",
        f"User={os.getlogin()}",
        f"CPU_Load={cpu_load}%",
        f"CPU_Cores={cpu_cores}",
        f"RAM_Used={ram_used}GB",
        f"RAM_Total={ram_total}GB",
        f"HDD_{DISK_DRIVE[0]}_Used={disk_used}GB",
        f"HDD_{DISK_DRIVE[0]}_Free={disk_free}GB",
        f"HDD_{DISK_DRIVE[0]}_Total={disk_total}GB",
    ]


def send_udp_data(ip: str, port: int, payload: str) -> None:
    """Отправляет текстовую строку по UDP на указанный IP и порт."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        data_bytes = payload.encode("utf-8")
        sock.sendto(data_bytes, (ip, port))
        print(f"Отправлено на {ip}:{port} ({len(data_bytes)} байт):")
        print(payload)


if __name__ == "__main__":
    print(f"Запуск отправки каждые {SEND_INTERVAL} сек. Нажмите Ctrl+C для остановки.")
    try:
        while True:
            metrics = get_system_metrics()
            message = DELIMITER.join(metrics)
            send_udp_data(TARGET_IP, TARGET_PORT, message)

            # Вычитаем 1 секунду, потраченную на замер cpu_percent(interval=1)
            sleep_time = max(0, SEND_INTERVAL - 1)
            time.sleep(sleep_time)
    except KeyboardInterrupt:
        print("\nОтправка остановлена пользователем.")
