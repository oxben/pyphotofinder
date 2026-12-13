r"""
Simple Tkinter GUI based on pyphotofinder.py (standalone, the needed classes are copied in this script).

Same steps as the command line script:
1. Parse the reference (destination) directory
2. List the photos present on the Android device (through ADB)
3. Find the Android photos missing from the reference directory
4. Copy the missing photos from the Android device to the synched directory
   (in YEAR-MONTH subdirectories, or 'dateless' when no date is in the filename)

The directories can also be given on the command line:
    pythonw pyphotofinderui.pyw [android_source dst_directory synched_directory]

The Android source defaults to ANDROID_DCIM_PATH.

User settings (File > Settings) are stored as JSON in ~/.androidphotosync, together with the
last 10 values of each path field (shown in the comboboxes).

Android Debug Bridge is used to retrieve the files from the Android device:
- Doc: https://developer.android.com/tools/adb?hl=en
- Download: https://developer.android.com/tools/releases/platform-tools#downloads

Shell commands supported by ADB mainly comes from Toybox:
- http://landley.net/toybox/status.html

Default photo filename on Pixel phones: PXL_20240423_084532187.jpg (len: 26)
Default photo filename on Motorola phones: IMG_20240423_084532187.jpg or IMG_20240423_084532187_HDR.jpg
Default video filename on Motorola phones: VID_20240423_084532187.mp4
Default photo filename on Samsung phones : YYYYMMDD_hhmmss.jpg

Author: oxben@free.fr
"""

import copy
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
import traceback
from itertools import islice
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText


# Android Debug Bridge path
ADB_PATH = r"C:\Apps\android-platform-tools-2612"
APP_NAME = "AndroidPhotoSync"

# Android default camera photos path
ANDROID_DCIM_PATH = "/sdcard/DCIM/Camera"

PHOTO_DATE_RE = re.compile(r"(?:[A-Z]+_)?(\d{4})(\d{2})\d{2}_\d{6}\d*.*\.\w{3}")


#-------------------------------------------------------------------------------
# Classes below are copied from pyphotofinder.py so that this script is standalone.
# They are not kept synchronized with the original script.
#-------------------------------------------------------------------------------

def banner(str):
    print("-------------------------------------------------------------------")
    print(str)
    print("-------------------------------------------------------------------")


class PyPhotoFinder:

    IDX_NAME = 0 # Index of the full file name (path) in a photo tuple (fullname, size).
    IDX_SIZE = 1 # Index of the file size, in bytes, in a photo tuple (fullname, size).

    def __init__(self, dst_dir, sync_dir, android_device, debug=False):
        '''
        Initialize the photo finder.

        Args:
            dst_dir: Reference (destination) directory where the photos are finally stored.
            sync_dir: Directory where the missing photos are copied.
            android_device: AndroidDevice instance used to list photos on the device.
            debug: If True, print additional debug information such as elapsed times.
        '''
        self._dst_dir = dst_dir
        self._sync_dir = sync_dir
        self._dst_photos = {}  # Dict key: basename value: [(fullname, size), ...]
        self._synched_photos = {}  # Photos already copied to the synched directory
        self._android_device = android_device
        self._android_photos = [] # List of tuples (fullname, size)
        self._debug = debug


    def list_android_photos(self, remote_path=ANDROID_DCIM_PATH):
        '''
        List all photos from the Android device and get their size
        '''
        banner("List Android photos")
        self._android_photos = self._android_device.stat_photos(remote_path)
        print(f"Found {len(self._android_photos)} photos on the Android device")
        if self._debug:
            print(f"First 4 photos:")
            print("\n".join(map(str, self._android_photos[:4])))


    def find_missing_android_photos(self):
        '''
        List Android photos not already present in the reference or synched directory
        '''
        banner("Find missing Android photos")

        print("\n".join(map(str, islice(self._dst_photos.items(), 4))))

        self._synched_photos = {}
        synched_dirs = 0
        start_time = time.time()
        for root, dirs, files in os.walk(self._sync_dir, topdown=False):
            print(root)
            synched_dirs += 1
            for name in files:
                if name.lower()[-4:] in (".jpg", ".mp4"):
                    path = os.path.join(root, name)
                    size = os.stat(path).st_size
                    if name in self._synched_photos:
                        self._synched_photos[name].append((path, size))
                    else:
                        self._synched_photos[name] = [(path, size)]
        end_time = time.time()
        print(
            f"Indexed {len(self._synched_photos)} photos from {self._sync_dir} "
            f"in {end_time - start_time:.1f} seconds"
        )
        print(f"{synched_dirs} Synched directories parsed")

        start_time = time.time()
        missing_destination_photos = {}
        missing_synched_photos = {}
        missing_photos = {}
        diff_size_photos = {}
        for photo in self._android_photos:
            basename = os.path.basename(photo[self.IDX_NAME])
            size = int(photo[self.IDX_SIZE])
            destination_photos = self._dst_photos.get(basename, [])
            synched_photos = self._synched_photos.get(basename, [])
            if destination_photos:
                if any(known_photo[self.IDX_SIZE] == size for known_photo in destination_photos):
                    continue
                if any(known_photo[self.IDX_SIZE] == size for known_photo in synched_photos):
                    continue
                diff_size_photos[basename] = photo
                continue

            missing_destination_photos[basename] = photo
            if any(known_photo[self.IDX_SIZE] == size for known_photo in synched_photos):
                missing_synched_photos[basename] = photo
            else:
                missing_photos[basename] = photo
        end_time = time.time()

        if self._debug:
            print(f"Elapsed time: {end_time - start_time:.3f} seconds")
        print(f"Missing photos in destination     : {len(missing_destination_photos)}")
        print(f"Missing photos already in Synched : {len(missing_synched_photos)}")
        print(f"Missing photos to copy from device: {len(missing_photos)}")
        if self._debug:
            print(f"First 4 missing photos to copy:")
            print("\n".join(map(str, islice(missing_photos.items(), 4))))
        print(f"Photos with non-matching size: {len(diff_size_photos)}")

        return missing_photos


    def copy_missing_android_photos(self, missing_photos, progress_callback=None, cancel_event=None):
        """
        For each missing photo, copy it from the Android device to the sync directory
        in a subdirectory named '<YEAR>-<MONTH>' using its date.
        The date is extracted from the filename.
        If no date is present copy it to 'dateless' directory.
        Use AndroidDevice.copy_file_from_device() to copy the file.

        Args:
            missing_photos (dict): Dictionary of missing photos with basename as
            key and photo info as value.
            progress_callback: Optional callback receiving a tuple of (completed,
                total, basename, success). Success is None while a file is being
                copied.
            cancel_event: Optional threading event checked between file transfers.

        Raises:
            RuntimeError: If one or more files could not be copied.

        Returns:
            bool: True if copying was cancelled, otherwise False.
        """
        banner("Copy missing photos...")

        start_time = time.time()
        copied = 0
        failed = 0
        cancelled = False
        total = len(missing_photos)
        for index, (basename, photo) in enumerate(missing_photos.items(), start=1):
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                break
            date_match = PHOTO_DATE_RE.match(basename)
            if date_match:
                year, month = date_match.groups()
                dest_dir = os.path.join(self._sync_dir, f"{year}-{month}")
            else:
                dest_dir = os.path.join(self._sync_dir, "dateless")
            os.makedirs(dest_dir, exist_ok=True)
            dest_path = os.path.join(dest_dir, basename)
            if progress_callback is not None:
                progress_callback((index - 1, total, basename, None))
            success = self._android_device.copy_file_from_device(photo[self.IDX_NAME], dest_path)
            if success:
                copied += 1
            else:
                failed += 1
            if progress_callback is not None:
                progress_callback((index, total, basename, success))
            if self._debug and success:
                print(f"Copied {basename} to {dest_path}")
        end_time = time.time()
        if cancelled:
            print(f"Copy cancelled after {copied + failed} of {total} photos; {failed} failed")
        else:
            print(f"Copied {copied} of {total} photos; {failed} failed")
        if self._debug:
            print(f"Elapsed time: {end_time - start_time:.3f} seconds")
        if failed:
            raise RuntimeError(f"Failed to copy {failed} of {total} photos")
        return cancelled


    def parse_reference_tree(self):
        '''
        Parse reference tree which is also the destination directory where the photos should be
        stored at the end.
        '''
        banner("Parse reference directory")
        parsed_dirs = 0
        dup_names = 0
        start_time = time.time()
        for root, dirs, files in os.walk(self._dst_dir, topdown=False):
            print(root)
            parsed_dirs += 1
            for name in files:
                if name.lower()[-4:] in (".jpg", ".mp4"):
                    path = os.path.join(root, name)
                    size = os.stat(path).st_size
                    if name in self._dst_photos.keys():
                        self._dst_photos[name].append((path, size))
                        dup_names += 1
                    else:
                        self._dst_photos[name] = [(path, size)]
        end_time= time.time()

        print(f"Indexed {len(self._dst_photos)} photos from {self._dst_dir} in {end_time - start_time:.1f} seconds")
        print(f"{parsed_dirs} directories parsed")
        print(f"{dup_names} duplicated names found")


class AndroidDevice:
    '''
    Class used to execute command on Android device
    '''

    def __init__(self, debug=False):
        '''Constructor'''
        self._debug = debug
        self.add_adb_to_path()


    def add_adb_to_path(self):
        '''Add the directory containing adb.exe to the PATH'''
        original_path = os.environ['PATH']
        if not ADB_PATH in original_path:
            os.environ['PATH'] = ADB_PATH + ";" + original_path  # Temporarily modify PATH


    def execute_shell_command(self, command_line):
        '''
        Execute Android shell command via ADB.
        Shell command passed in must not contains spaces in the argument values (eg. in paths)
        Return stdout content when command succeeds, None otherwise
        '''
        if self._debug:
            banner(f"Executing command: {command_line}")
        command = ['adb', 'shell'] + command_line.split(' ')
        if self._debug:
            print(command)

        start_time = time.time()
        result = subprocess.run(command, capture_output=True, text=True)
        end_time = time.time()

        if result.returncode != 0:
            print("ERROR: " + result.stderr)
            return None
        if self._debug:
            print(f"Elapsed time: {end_time - start_time:.3f} seconds")
        return result.stdout


    def stat_photos(self, remote_path=ANDROID_DCIM_PATH):
        '''
        Use stat command to list all photos contained under the specified directory
        of an Android device and get their size

        Raises:
            RuntimeError: If ADB cannot stat the photos.
        '''
        result = self.execute_shell_command(f"stat -c %n@%s {remote_path}/*.jpg {remote_path}/*.mp4")
        if result is None:
            raise RuntimeError(
                "Failed to stat photos. Check the ADB error above and confirm the device "
                "is connected and authorized (run `adb devices`)."
            )
        files_and_sizes = [tuple(line.split('@')) for line in result.splitlines()]
        return files_and_sizes  # Return as a list of tuples (filename, size_in_bytes)


    def copy_file_from_device(self, src, dst):
        '''Copy the specified src file from the Android device to the dst directory'''
        command = ['adb', 'pull', src, dst]
        result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode != 0:
            print("ERROR: " + result.stderr)
            return False
        return True


#-------------------------------------------------------------------------------


# User settings file, stored as JSON in the home directory
SETTINGS_PATH = os.path.join(os.path.expanduser("~"), ".androidphotosync")

DEFAULT_SETTINGS = {
    "debug": False,
    "history": {},  # Last used values of each path field, most recent first
    "max_progress_updates": 100,
}

# Maximum number of remembered values for each path field
MAX_HISTORY = 10

# Initial values of the path fields when there is no command line argument nor history
DEFAULT_PATHS = {
    "android_source": ANDROID_DCIM_PATH,
    "destination": "D:\\Photos\\",
    "synched": "E:\\SyncPhonePhotos\\synched\\",
}


class Settings(dict):
    '''User settings, loaded from and saved to SETTINGS_PATH as JSON'''

    def __init__(self):
        super().__init__(copy.deepcopy(DEFAULT_SETTINGS))
        self.load()

    def load(self):
        '''Load the settings file; missing or invalid files leave the defaults in place'''
        try:
            with open(SETTINGS_PATH, encoding="utf-8") as settings_file:
                stored = json.load(settings_file)
        except (OSError, ValueError):
            return
        if isinstance(stored, dict):
            self.update(stored)
            max_progress_updates = self["max_progress_updates"]
            if not isinstance(max_progress_updates, int) or isinstance(max_progress_updates, bool) or max_progress_updates < 1:
                self["max_progress_updates"] = DEFAULT_SETTINGS["max_progress_updates"]
                print("WARNING: Invalid max_progress_updates setting; using 100.")

    def save(self):
        with open(SETTINGS_PATH, "w", encoding="utf-8") as settings_file:
            json.dump(self, settings_file, indent=4)

    def history(self, key):
        '''Return the remembered values for the path field key, most recent first'''
        history = self["history"]
        values = history.get(key) if isinstance(history, dict) else None
        if not isinstance(values, list):
            return []
        return [value for value in values if isinstance(value, str)][:MAX_HISTORY]

    def add_to_history(self, key, value):
        '''Remember value as the most recent one for the path field key, keeping at most MAX_HISTORY values'''
        if not isinstance(self["history"], dict):
            self["history"] = {}
        values = [value] + [old for old in self.history(key) if old != value]
        self["history"][key] = values[:MAX_HISTORY]


class QueueWriter:
    '''File-like object forwarding written text to a queue (sys.stdout is None under pythonw)'''

    def __init__(self, output_queue):
        self._queue = output_queue

    def write(self, text):
        if text:
            self._queue.put(text)
        return len(text) if text else 0

    def flush(self):
        pass


class PyPhotoFinderUI(tk.Tk):

    def __init__(self, directories):
        super().__init__()
        self.title(APP_NAME)
        self.geometry("900x600")

        self._log_queue = queue.Queue()
        self._done_queue = queue.Queue()
        self._progress_queue = queue.Queue()
        self._missing_filenames_prompt_queue = queue.Queue()
        self._cancel_copy_event = threading.Event()
        sys.stdout = QueueWriter(self._log_queue)
        sys.stderr = sys.stdout

        self._finder = None
        self._android = None
        self._reference_parsed = False
        self._android_listed = False
        self._missing_photos = {}
        self._busy = False

        self._settings = Settings()
        self._src_var = tk.StringVar()
        self._dst_var = tk.StringVar()
        self._sync_var = tk.StringVar()
        self._copy_progress_text = tk.StringVar()
        self._copy_progress_maximum = 1
        self._copy_progress_value = 0
        self._path_vars = {
            "android_source": self._src_var,
            "destination": self._dst_var,
            "synched": self._sync_var,
        }
        # Command line values take precedence over the last used ones, then the defaults
        for (key, var), argument in zip(self._path_vars.items(), directories):
            history = self._settings.history(key)
            var.set(argument or (history[0] if history else DEFAULT_PATHS[key]))
        self._status_var = tk.StringVar(value="Ready")

        self._build_menu()
        self._build_widgets()
        self._update_buttons()
        self.after(100, self._poll_log)

    def _build_widgets(self):
        dirs_frame = ttk.LabelFrame(self, text="Directories")
        dirs_frame.pack(fill=tk.X, padx=8, pady=8)
        dirs_frame.columnconfigure(1, weight=1)
        rows = (
            ("Android source:", "android_source"),
            ("Destination (reference):", "destination"),
            ("Synched:", "synched"),
        )
        self._path_combos = {}
        for row, (label, key) in enumerate(rows):
            var = self._path_vars[key]
            ttk.Label(dirs_frame, text=label).grid(row=row, column=0, sticky=tk.W, padx=4, pady=2)
            combo = ttk.Combobox(dirs_frame, textvariable=var, values=self._settings.history(key))
            combo.grid(row=row, column=1, sticky=tk.EW, padx=4, pady=2)
            self._path_combos[key] = combo
            if key != "android_source":
                ttk.Button(dirs_frame, text="Browse...",
                           command=lambda v=var: self._browse(v)).grid(row=row, column=2, padx=4, pady=2)

        buttons_frame = ttk.Frame(self)
        buttons_frame.pack(fill=tk.X, padx=8)
        self._buttons = {}
        actions = (
            ("parse", "1. Parse reference", self._parse_reference),
            ("list", "2. List Android photos", self._list_android),
            ("find", "3. Find missing", self._find_missing),
            ("copy", "4. Copy missing", self._copy_missing),
            ("all", "Run 1-3", self._run_all),
        )
        for key, text, command in actions:
            button = ttk.Button(buttons_frame, text=text, command=command)
            button.pack(side=tk.LEFT, padx=(0, 4))
            self._buttons[key] = button
        ttk.Button(buttons_frame, text="Clear log", command=self._clear_log).pack(side=tk.RIGHT)

        self._copy_progress_frame = ttk.Frame(self)
        ttk.Label(self._copy_progress_frame, textvariable=self._copy_progress_text, anchor=tk.W).pack(fill=tk.X)
        progress_row = ttk.Frame(self._copy_progress_frame)
        progress_row.pack(fill=tk.X, pady=(2, 0))
        self._copy_progress = ttk.Progressbar(progress_row, mode="determinate", maximum=1)
        self._copy_progress.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._cancel_copy_button = ttk.Button(
            progress_row, text="Cancel", command=self._cancel_copy, state=tk.DISABLED)
        self._cancel_copy_button.pack(side=tk.LEFT, padx=(8, 0))

        self._activity_progress_frame = ttk.Frame(self)
        self._activity_progress = ttk.Progressbar(
            self._activity_progress_frame, mode="indeterminate")
        self._activity_progress.pack(fill=tk.X)

        self._log = ScrolledText(self, state=tk.DISABLED, wrap=tk.NONE, font=("Consolas", 9))
        self._log.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

        ttk.Label(self, textvariable=self._status_var, relief=tk.SUNKEN, anchor=tk.W).pack(fill=tk.X)

    def _build_menu(self):
        menubar = tk.Menu(self)
        file_menu = tk.Menu(menubar, tearoff=False)
        file_menu.add_command(label="Settings...", command=self._show_settings)
        file_menu.add_separator()
        file_menu.add_command(label="Exit", command=self.destroy)
        menubar.add_cascade(label="File", menu=file_menu)
        self.configure(menu=menubar)

    def _show_settings(self):
        dialog = tk.Toplevel(self)
        dialog.title("Settings")
        dialog.resizable(False, False)
        dialog.transient(self)

        debug_var = tk.BooleanVar(value=self._settings["debug"])
        ttk.Checkbutton(dialog, text="Debug mode", variable=debug_var).pack(anchor=tk.W, padx=16, pady=(16, 8))
        max_progress_updates_var = tk.StringVar(value=str(self._settings["max_progress_updates"]))
        progress_frame = ttk.Frame(dialog)
        progress_frame.pack(fill=tk.X, padx=16, pady=(0, 8))
        ttk.Label(progress_frame, text="Maximum progress updates:").pack(side=tk.LEFT)
        ttk.Entry(progress_frame, textvariable=max_progress_updates_var, width=8).pack(side=tk.RIGHT)
        ttk.Label(dialog, text="Debug mode updates the bar for every photo.").pack(
            anchor=tk.W, padx=16, pady=(0, 8))

        def apply():
            try:
                max_progress_updates = int(max_progress_updates_var.get())
            except ValueError:
                max_progress_updates = 0
            if max_progress_updates < 1:
                messagebox.showerror(
                    APP_NAME,
                    "Maximum progress updates must be a positive whole number.",
                    parent=dialog,
                )
                return
            self._settings["debug"] = debug_var.get()
            self._settings["max_progress_updates"] = max_progress_updates
            try:
                self._settings.save()
            except OSError as error:
                messagebox.showerror(APP_NAME, f"Cannot save settings to {SETTINGS_PATH}:\n{error}",
                                     parent=dialog)
                return
            self._apply_settings()
            dialog.destroy()

        buttons = ttk.Frame(dialog)
        buttons.pack(anchor=tk.E, padx=16, pady=(0, 16))
        ttk.Button(buttons, text="OK", command=apply).pack(side=tk.LEFT, padx=(0, 4))
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side=tk.LEFT)
        dialog.bind("<Escape>", lambda event: dialog.destroy())

        # Center the dialog over the main window, Tk does not position it relative to its parent
        dialog.update_idletasks()
        x = self.winfo_rootx() + (self.winfo_width() - dialog.winfo_reqwidth()) // 2
        y = self.winfo_rooty() + (self.winfo_height() - dialog.winfo_reqheight()) // 2
        dialog.geometry(f"+{max(x, 0)}+{max(y, 0)}")
        dialog.grab_set()

    def _apply_settings(self):
        debug = self._settings["debug"]
        if self._android is not None:
            self._android._debug = debug
        if self._finder is not None:
            self._finder._debug = debug

    def _browse(self, var):
        directory = filedialog.askdirectory(initialdir=var.get() or None)
        if directory:
            var.set(directory.replace("/", "\\"))

    # Log handling

    def _poll_log(self):
        chunks = []
        while True:
            try:
                chunks.append(self._log_queue.get_nowait())
            except queue.Empty:
                break
        if chunks:
            self._log.configure(state=tk.NORMAL)
            self._log.insert(tk.END, "".join(chunks))
            self._log.see(tk.END)
            self._log.configure(state=tk.DISABLED)
        while True:
            try:
                completed, total, basename, success = self._progress_queue.get_nowait()
            except queue.Empty:
                break
            debug = self._settings["debug"]
            progress_steps = total if debug else self._settings["max_progress_updates"]
            maximum = max(1, min(total, progress_steps))
            if maximum != self._copy_progress_maximum:
                self._copy_progress.configure(maximum=maximum, value=0)
                self._copy_progress_maximum = maximum
                self._copy_progress_value = 0
            value = completed if total <= progress_steps else completed * progress_steps // total
            progress_changed = value != self._copy_progress_value
            if progress_changed:
                self._copy_progress.configure(value=value)
                self._copy_progress_value = value
            if success is None:
                state = "Copying"
                position = completed + 1
            else:
                state = "Copied" if success else "Failed"
                position = completed
            if debug or progress_changed or not self._copy_progress_text.get():
                filename = f": {basename}" if debug else ""
                self._copy_progress_text.set(f"{state} {position} of {total}{filename}")
        try:
            missing_filenames = self._missing_filenames_prompt_queue.get_nowait()
        except queue.Empty:
            pass
        else:
            if missing_filenames and messagebox.askyesno(
                    APP_NAME,
                    f"Display the names of all {len(missing_filenames)} photos that would be copied?",
                    parent=self):
                print("\nMissing photos to copy:")
                print("\n".join(missing_filenames))
        try:
            error, cancelled = self._done_queue.get_nowait()
            self._done(error, cancelled)
        except queue.Empty:
            pass
        self.after(100, self._poll_log)

    def _clear_log(self):
        self._log.configure(state=tk.NORMAL)
        self._log.delete("1.0", tk.END)
        self._log.configure(state=tk.DISABLED)

    # Button state

    def _update_buttons(self):
        idle = "disabled" if self._busy else "normal"
        self._buttons["parse"].configure(state=idle)
        self._buttons["list"].configure(state=idle)
        self._buttons["all"].configure(state=idle)
        self._buttons["find"].configure(
            state="normal" if not self._busy and self._reference_parsed and self._android_listed else "disabled")
        self._buttons["copy"].configure(
            state="normal" if not self._busy and self._missing_photos else "disabled")

    # Actions (executed in a worker thread)

    def _directories(self):
        return self._src_var.get().strip(), self._dst_var.get().strip(), self._sync_var.get().strip()

    def _new_finder(self):
        _, dst_dir, sync_dir = self._directories()
        debug = self._settings["debug"]
        if self._android is None:
            self._android = AndroidDevice(debug=debug)
        self._android._debug = debug
        finder = PyPhotoFinder(dst_dir, sync_dir, self._android, debug=debug)
        return finder

    def _remember_paths(self, keys):
        '''Add the current values of the path fields to the history and save the settings'''
        for key in keys:
            value = self._path_vars[key].get().strip()
            if value:
                self._settings.add_to_history(key, value)
                self._path_combos[key].configure(values=self._settings.history(key))
        try:
            self._settings.save()
        except OSError as error:
            print(f"WARNING: Cannot save settings to {SETTINGS_PATH}: {error}")

    def _run_in_thread(
        self,
        status,
        work,
        remembered_paths=(),
        show_copy_progress=False,
        show_indeterminate_progress=False,
    ):
        if self._busy:
            return
        self._remember_paths(remembered_paths)
        self._busy = True
        self._status_var.set(status + "...")
        self._copy_progress.configure(maximum=1, value=0)
        self._copy_progress_maximum = 1
        self._copy_progress_value = 0
        self._copy_progress_text.set("")
        self._cancel_copy_event.clear()
        self._activity_progress.stop()
        self._activity_progress_frame.pack_forget()
        if show_copy_progress:
            self._cancel_copy_button.configure(state=tk.NORMAL, text="Cancel")
            self._copy_progress_frame.pack(fill=tk.X, padx=8, pady=(8, 0), before=self._log)
        else:
            self._cancel_copy_button.configure(state=tk.DISABLED, text="Cancel")
            self._copy_progress_frame.pack_forget()
            if show_indeterminate_progress:
                self._activity_progress_frame.pack(
                    fill=tk.X, padx=8, pady=(8, 0), before=self._log)
                self._activity_progress.start()
        self._update_buttons()

        def target():
            error = False
            cancelled = False
            try:
                cancelled = work() is True
            except Exception:
                error = True
                traceback.print_exc()
            self._done_queue.put((error, cancelled))

        threading.Thread(target=target, daemon=True).start()

    def _done(self, error, cancelled=False):
        self._busy = False
        if error:
            self._status_var.set("Failed, see log")
        elif cancelled:
            self._status_var.set("Cancelled")
        else:
            self._status_var.set("Done")
        self._cancel_copy_button.configure(state=tk.DISABLED, text="Cancel")
        self._activity_progress.stop()
        self._activity_progress_frame.pack_forget()
        self._copy_progress_frame.pack_forget()
        self._update_buttons()

    def _cancel_copy(self):
        if not self._busy or self._cancel_copy_event.is_set():
            return
        self._cancel_copy_event.set()
        self._cancel_copy_button.configure(state=tk.DISABLED, text="Cancelling...")
        self._status_var.set("Cancelling after current photo...")

    def _check_directory(self, path, name):
        if not path or not os.path.isdir(path):
            messagebox.showerror(APP_NAME, f"{name} directory does not exist:\n{path}")
            return False
        return True

    def _parse_reference(self):
        _, dst_dir, _ = self._directories()
        if not self._check_directory(dst_dir, "Destination"):
            return
        self._reference_parsed = False
        self._missing_photos = {}
        self._finder = self._new_finder()
        self._android_listed = False
        self._run_in_thread(
            "Parsing reference directory",
            self._do_parse_reference,
            ("destination",),
            show_indeterminate_progress=True,
        )

    def _do_parse_reference(self):
        self._finder.parse_reference_tree()
        self._reference_parsed = True

    def _list_android(self):
        if self._finder is None:
            self._finder = self._new_finder()
        self._android_listed = False
        self._missing_photos = {}
        self._run_in_thread(
            "Listing Android photos",
            self._do_list_android,
            ("android_source",),
            show_indeterminate_progress=True,
        )

    def _do_list_android(self):
        self._finder.list_android_photos(self._src_var.get().strip() or ANDROID_DCIM_PATH)
        self._android_listed = True

    def _find_missing(self):
        self._missing_photos = {}
        self._run_in_thread("Finding missing photos", self._do_find_missing)

    def _do_find_missing(self):
        self._missing_photos = self._finder.find_missing_android_photos()
        self._missing_filenames_prompt_queue.put(sorted(self._missing_photos))

    def _copy_missing(self):
        _, _, sync_dir = self._directories()
        if not sync_dir:
            messagebox.showerror(APP_NAME, "Synched directory is not set")
            return
        if not messagebox.askyesno(
                APP_NAME,
                f"Copy {len(self._missing_photos)} photos from the Android device to\n{sync_dir} ?"):
            return
        self._finder._sync_dir = sync_dir
        self._run_in_thread(
            "Copying missing photos",
            self._do_copy_missing,
            ("synched",),
            show_copy_progress=True,
        )

    def _do_copy_missing(self):
        return self._finder.copy_missing_android_photos(
            self._missing_photos,
            progress_callback=self._progress_queue.put,
            cancel_event=self._cancel_copy_event,
        )

    def _run_all(self):
        _, dst_dir, _ = self._directories()
        if not self._check_directory(dst_dir, "Destination"):
            return
        self._reference_parsed = False
        self._android_listed = False
        self._missing_photos = {}
        self._finder = self._new_finder()
        self._run_in_thread(
            "Running steps 1-3",
            self._do_run_all,
            ("android_source", "destination"),
            show_indeterminate_progress=True,
        )

    def _do_run_all(self):
        self._do_parse_reference()
        self._do_list_android()
        self._do_find_missing()


def main():
    directories = (sys.argv[1:4] + ["", "", ""])[:3]
    PyPhotoFinderUI(directories).mainloop()


if __name__ == "__main__":
    main()
