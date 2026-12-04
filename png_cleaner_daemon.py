import os
import sys
import time
import logging
import threading
from pathlib import Path
from PIL import Image, UnidentifiedImageError
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler


# ============================================================================
# НАСТРОЙКИ И ПУТИ
# ============================================================================

def get_base_path():
    """Возвращает путь к директории, где лежит скрипт или .exe"""
    if getattr(sys, 'frozen', False):
        return Path(sys.executable).parent
    return Path(__file__).parent.resolve()


BASE_PATH = get_base_path()
LOG_FILE = Path.home() / "Downloads" / "png_cleaner.log"

# Поддерживаемые форматы изображений
SUPPORTED_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.webp', '.bmp', '.tiff'}

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(message)s',
    handlers=[
        logging.FileHandler(LOG_FILE, encoding='utf-8'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)


# ============================================================================
# ОБРАБОТЧИК СОБЫТИЙ ФАЙЛОВОЙ СИСТЕМЫ
# ============================================================================

class ImageCleanHandler(FileSystemEventHandler):
    """
    Реагирует на события создания/изменения файлов изображений.
    Поддерживает: PNG, JPG, JPEG, WEBP, BMP, TIFF
    """

    def __init__(self):
        super().__init__()
        self._pending = {}
        self._lock = threading.Lock()

    def _is_image(self, path):
        """Проверяет, что это изображение и не временный файл"""
        try:
            if not path.is_file():
                return False
            if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
                return False
            name = path.name
            if name.startswith('.') or name.startswith('~'):
                return False
            if name.endswith(('.crdownload', '.part', '.tmp', '.download')):
                return False
            return True
        except OSError:
            return False

    def _schedule_clean(self, path):
        with self._lock:
            self._pending[path] = time.time()

    def _process_pending(self):
        now = time.time()
        to_process = []

        with self._lock:
            for path, last_event in list(self._pending.items()):
                if not path.exists():
                    del self._pending[path]
                    continue
                if now - last_event >= 1.5:
                    to_process.append(path)
                    del self._pending[path]

        for path in to_process:
            self._clean_file(path)

    def _clean_file(self, path):
        """Очищает метаданные изображения"""
        try:
            with Image.open(path) as img:
                original_format = img.format.upper() if img.format else 'PNG'
                
                # Извлекаем ТОЛЬКО пиксели
                pixel_data = list(img.getdata())
                
                # Создаём чистый холст
                clean_img = Image.new(img.mode, img.size)
                clean_img.putdata(pixel_data)
                
                # Для JPG конвертируем RGBA в RGB (JPG не поддерживает прозрачность)
                if original_format in ['JPEG', 'JPG']:
                    if clean_img.mode in ('RGBA', 'P', 'LA', 'PA'):
                        clean_img = clean_img.convert('RGB')
                    # Сохраняем как JPEG с максимальным качеством
                    clean_img.save(path, format='JPEG', quality=95, optimize=True)
                else:
                    # PNG, WEBP, BMP, TIFF — сохраняем как PNG (без потерь)
                    clean_img.save(path, format='PNG', optimize=True)
                
                logger.info(f"✓ Очищено: {path.name} ({original_format})")

        except UnidentifiedImageError:
            logger.warning(f"✗ Повреждён или не изображение: {path.name}")
        except PermissionError:
            logger.warning(f"✗ Нет доступа (файл занят?): {path.name}")
            with self._lock:
                self._pending[path] = time.time()
        except Exception as e:
            logger.error(f"✗ Ошибка [{path.name}]: {e}")

    def on_created(self, event):
        if event.is_directory:
            return
        path = Path(event.src_path)
        if self._is_image(path):
            self._schedule_clean(path)

    def on_modified(self, event):
        if event.is_directory:
            return
        path = Path(event.src_path)
        if self._is_image(path):
            self._schedule_clean(path)

    def on_moved(self, event):
        if event.is_directory:
            return
        path = Path(event.dest_path)
        if self._is_image(path):
            self._schedule_clean(path)


# ============================================================================
# ДЕМОН
# ============================================================================

class ImageCleanerDaemon:
    def __init__(self, watch_folder=None):
        if watch_folder is None:
            self.watch_folder = Path.home() / "Downloads"
        else:
            self.watch_folder = Path(watch_folder)

        if not self.watch_folder.exists():
            logger.error(f"Папка не найдена: {self.watch_folder}")
            sys.exit(1)

        self.handler = ImageCleanHandler()
        self.observer = Observer()
        self.observer.schedule(self.handler, str(self.watch_folder), recursive=False)

    def run(self):
        logger.info(f"Монитор запущен. Слежу за: {self.watch_folder}")
        logger.info("Поддерживаемые форматы: PNG, JPG, JPEG, WEBP, BMP, TIFF")
        logger.info(f"Лог-файл: {LOG_FILE}")
        logger.info("Нажмите Ctrl+C для остановки.\n")

        self.observer.start()

        try:
            while True:
                self.handler._process_pending()
                time.sleep(0.5)
        except KeyboardInterrupt:
            logger.info("\nОстановка монитора...")
            self.observer.stop()
        except Exception as e:
            logger.error(f"Критическая ошибка: {e}")
            self.observer.stop()

        self.observer.join()
        logger.info("Монитор остановлен.")


# ============================================================================
# АВТОЗАГРУЗКА WINDOWS
# ============================================================================

def install_autostart():
    if sys.platform != 'win32':
        logger.error("Автозагрузка реализована только для Windows")
        return False

    try:
        import winreg

        if getattr(sys, 'frozen', False):
            executable = str(sys.executable)
            command = f'"{executable}"'
        else:
            script_path = os.path.abspath(__file__)
            pythonw_path = sys.executable.replace('python.exe', 'pythonw.exe')
            if not os.path.exists(pythonw_path):
                pythonw_path = sys.executable
            command = f'"{pythonw_path}" "{script_path}"'

        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0, winreg.KEY_SET_VALUE
        )
        winreg.SetValueEx(key, "ImageCleanerDaemon", 0, winreg.REG_SZ, command)
        winreg.CloseKey(key)

        logger.info("✓ Добавлено в автозагрузку Windows")
        logger.info(f"Команда: {command}")
        return True

    except Exception as e:
        logger.error(f"Ошибка установки автозагрузки: {e}")
        return False


def remove_autostart():
    if sys.platform != 'win32':
        logger.error("Автозагрузка реализована только для Windows")
        return False

    try:
        import winreg
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0, winreg.KEY_SET_VALUE
        )
        try:
            winreg.DeleteValue(key, "ImageCleanerDaemon")
            logger.info("✓ Удалено из автозагрузки")
        except FileNotFoundError:
            logger.warning("Не найдено в автозагрузке")
        winreg.CloseKey(key)
        return True
    except Exception as e:
        logger.error(f"Ошибка удаления автозагрузки: {e}")
        return False


# ============================================================================
# ТОЧКА ВХОДА
# ============================================================================

if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Image Cleaner Daemon (watchdog)")
    parser.add_argument("--folder", type=str,
                        help="Папка для мониторинга (по умолчанию Downloads)")
    parser.add_argument("--install-autostart", action="store_true",
                        help="Добавить в автозагрузку Windows")
    parser.add_argument("--remove-autostart", action="store_true",
                        help="Удалить из автозагрузки")

    args = parser.parse_args()

    if args.install_autostart:
        install_autostart()
        sys.exit(0)

    if args.remove_autostart:
        remove_autostart()
        sys.exit(0)

    daemon = ImageCleanerDaemon(watch_folder=args.folder)
    daemon.run()