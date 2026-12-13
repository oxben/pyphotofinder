#!/usr/bin/python3

r"""
Script to synchronize photos from two directories or from an Android device
and a directory.

Find files from src_dir not present in dst_dir and move them to synched_dir
python .\pyphotofinder.py E:\SyncPhonePhotos\PhotosPixel4a\ D:\Photos\ E:\SyncPhonePhotos\synched\

Algorithm (steps executed by main()):
1. Read src_directory, dst_directory and synched_directory from the command line
   (print usage and exit if fewer than 3 arguments are given).
2. Create an AndroidDevice (ADB wrapper) and a PyPhotoFinder.
3. parse_reference_tree(): walk dst_directory (the reference tree where photos are
   finally stored) and index every .jpg/.mp4 file by basename as
   {basename: [(fullpath, size), ...]}. Duplicated basenames are kept in the list
   and counted.
4. list_android_photos(): list the photos in the Android camera directory
   (ANDROID_DCIM_PATH) through ADB and get their name and size.
5. find_missing_android_photos(): for each Android photo, look up its basename in
   the index:
   - basename not indexed: the photo is missing from dst_directory;
   - basename indexed but no entry with the same size: the photo is reported as
     having a non-matching size;
   - basename indexed with an entry of the same size: the photo is already present.
   The number of missing photos and of photos with non-matching size is printed,
   and the missing photos are returned.
6. (Currently disabled) parse_import_tree(): walk src_directory and, for each
   .jpg/.mp4 file, check whether a file with the same name and size exists in the
   index. Matching files are moved to synched_directory; the others are moved to
   synched_directory\missing\YEAR-MONTH\ (date extracted from the filename, e.g.
   PXL_20240423_084532187.jpg) or to synched_directory\missing\ if no date can be
   extracted.
   Pulling missing photos from the Android device to src_directory is not
   implemented yet (see pull_android_photos_to_src_dir()).

Android Debug Bridge is used to retrieve the files from the Android device:
- Doc: https://developer.android.com/tools/adb?hl=en
- Download: https://developer.android.com/tools/releases/platform-tools#downloads

Shell commands supported by ADB mainly comes from Toybox:
- http://landley.net/toybox/status.html

Default photo filename on Pixel phones: PXL_20240423_084532187.jpg (len: 26)
Samsung photo filename format: YYYYMMDD_hhmmss.jpg

Author: oxben@free.fr
"""

from itertools import islice
import os
import re
import shutil
import subprocess
import sys
import time


# Android Debug Bridge path
ADB_PATH = r"C:\Apps\android-platform-tools-2612"

# Android default camera photos path
ANDROID_DCIM_PATH = "/sdcard/DCIM/Camera"
PHOTO_DATE_RE = re.compile(r"(?:[A-Z]+_)?(\d{4})(\d{2})\d{2}_\d{6}\d*.*\.\w{3}")

# Debug mode
DEBUG=True


#-------------------------------------------------------------------------------

def main():
    if len(sys.argv) < 4:
        print(f"Usage: {sys.argv[0]} src_directory dst_directory synched_directory")
        print("")
        print("Example:")
        print("  python .\pyphotofinder.py E:\SyncPhonePhotos\PhotosPixel4a\ D:\Photos\ E:\SyncPhonePhotos\synched\ ")
        return 1

    src_dir = sys.argv[1]
    dst_dir = sys.argv[2]
    sync_dir = sys.argv[3]

    banner("AndroidPhotoSync")
    android = AndroidDevice(debug=DEBUG)
    finder = PyPhotoFinder(src_dir, dst_dir, sync_dir, android, debug=DEBUG)
    finder.parse_reference_tree()
    finder.list_android_photos()
    finder.find_missing_android_photos()

    # Ask user if they want to pull missing photos from the Android device to the source directory
    user_input = input("Do you want to pull missing photos from the Android device to the source directory? (y/n): ")
    if user_input.lower() == "y":
        finder.pull_android_photos_to_src_dir()

    #finder.parse_import_tree()

    # android_photos = android.list_photos()
    # banner(f"Android Photos: {len(android_photos)}")
    # print(f"{android_photos[0]}\n{android_photos[1]}")

    # android_photos = android.stat_photos()
    # banner(f"Android Photos and Sizes: {len(android_photos)}")
    # print(f"{android_photos[0]}\n{android_photos[1]}")


#-------------------------------------------------------------------------------

def banner(str):
    print("-------------------------------------------------------------------")
    print(str)
    print("-------------------------------------------------------------------")


#-------------------------------------------------------------------------------

class PyPhotoFinder:

    IDX_NAME = 0 # Index of the full file name (path) in a photo tuple (fullname, size).
    IDX_SIZE = 1 # Index of the file size, in bytes, in a photo tuple (fullname, size).
    
    def __init__(self, src_dir, dst_dir, sync_dir, android_device, debug=False):
        '''
        Initialize the photo finder.

        Args:
            src_dir: Import directory containing the photos to synchronize.
            dst_dir: Reference (destination) directory where the photos are finally stored.
            sync_dir: Directory where already synchronized photos are moved.
            android_device: AndroidDevice instance used to list photos on the device.
            debug: If True, print additional debug information such as elapsed times.
        '''
        self._src_dir = src_dir
        self._dst_dir = dst_dir
        self._sync_dir = sync_dir
        self._dst_photos = {}  # Dict key: basename value: [(fullname, size), ...]
        self._android_device = android_device
        self._android_photos = [] # List of tuples (fullname, size)
        self._debug = debug


    def list_android_photos(self, remote_path=ANDROID_DCIM_PATH):
        '''
        List all photos from the Android device and get their size
        '''
        banner("List Android photos")
        self._android_photos = self._android_device.stat_photos(remote_path)
        print(f"Android photos: {len(self._android_photos)}")
        print("\n".join(map(str, self._android_photos[:4])))


    def pull_android_photos_to_src_dir():
        '''
        Pull photos from the Android device to the source directory on the PC
        '''
        # List all Android photos
        # For each photo check if it is already present in the synched directory
        # Pull photo if it is absent from the synched directory
        pass


    def find_missing_android_photos(self):
        '''
        List photos that are present on the Android device but not in the destination directory
        '''
        banner("Find missing Android photos")

        print("\n".join(map(str, islice(self._dst_photos.items(), 4))))

        start_time = time.time()
        missing_photos = {}
        diff_size_photos = {}
        for photo in self._android_photos:
            basename = os.path.basename(photo[self.IDX_NAME])
            size = int(photo[self.IDX_SIZE])
            if basename in self._dst_photos:
                found = False
                for dst_photo in self._dst_photos[basename]:
                    if dst_photo[self.IDX_SIZE] == size:
                        found = True
                if not found:
                    diff_size_photos[basename] = photo
            else:
                missing_photos[basename] = photo
        end_time = time.time()

        if self._debug:
            print(f"Elapsed time: {end_time - start_time:.3f} seconds")
        print(f"Missing photos: {len(missing_photos)}")
        print("\n".join(map(str, islice(missing_photos.items(), 4))))
        print(f"Photos with non-matching size: {len(diff_size_photos)}")

        return missing_photos


    def copy_missing_android_photos(self, missing_photos):
        """
        For each missing photo, copy it from the Android device to the sync directory
        in a subdirectory named '<YEAR>-<MONTH>' using its date.
        The date is extracted from the filename.
        If no date is present copy it to 'dateless' directory.
        Use AndroidDevice.copy_file_from_device() to opy the file.

        Args:
            missing_photos (dict): Dictionary of missing photos with basename as
            key and photo info as value.
        """
        banner("Copy missing photos...")

        start_time = time.time()
        for basename, photo in missing_photos.items():
            date_match = PHOTO_DATE_RE.match(basename)
            if date_match:
                year, month = date_match.groups()
                dest_dir = os.path.join(self._sync_dir, f"{year}-{month}")
            else:
                dest_dir = os.path.join(self._sync_dir, "dateless")
            os.makedirs(dest_dir, exist_ok=True)
            dest_path = os.path.join(dest_dir, basename)
            self._android_device.copy_file_from_device(photo[self.IDX_NAME], dest_path)
            if self._debug:
                print(f"Copied {basename} to {dest_path}")
        end_time = time.time()
        if self._debug:
            print(f"Elapsed time: {end_time - start_time:.3f} seconds")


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


    def parse_import_tree(self):
        '''
        Parse import tree, the directory that contains the photos to synchronized
        '''
        banner("Synchronize files")
        files_checked = 0
        files_present = 0
        files_missing = 0
        # Regex for extracting date (year, month) from photos filename
        img_re = PHOTO_DATE_RE

        # Go through the source tree
        start_time = time.time()
        for root, dirs, files in os.walk(self._src_dir, topdown=False):
            print(root)
            for name in files:
                files_checked += 1
                # For each jpg or mp4 files in the tree, check if a file with the same name and size
                # exists in the reference directory
                if name.lower()[-4:] in (".jpg", ".mp4"):
                    path = os.path.join(root, name)
                    size = os.stat(path).st_size
                    found = False
                    if name in self._dst_photos.keys():
                        for photo in self._dst_photos[name]:
                            if photo[1] == size:
                                found = True
                                files_present += 1
                                # Move file to synched_dir
                                shutil.move(path, os.path.join(self._sync_dir, name))
                                break
                    if not found:
                        # The file is not present in the reference directory
                        files_missing += 1
                        # Move file to 'missing/YEAR/MONTH/' subdir in synched_dir if date can be extracted
                        # Move to 'missing/' subdir otherwise
                        match = img_re.match(name)
                        if (match):
                            year = match.group(1)
                            month = match.group(2)
                            sync_subdir = os.path.join(self._sync_dir, "missing", year + "-" + month)
                            os.makedirs(sync_subdir, exist_ok=True)
                            shutil.move(path, os.path.join(sync_subdir, name))
                        else:
                            shutil.move(path, os.path.join(self._sync_dir, "missing", name))
                else:
                    print(name)
        end_time = time.time()

        print(f"Checked {files_checked} photos in {end_time - start_time:.1f} seconds")
        print(f"{files_present} files matched")
        print(f"{files_missing} files missing from {self._dst_dir}")


#-------------------------------------------------------------------------------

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


    def list_photos(self, remote_path='/sdcard/DCIM/Camera'):
        '''
        List all photos (jpg and mp4) in the specified directory and its subdirectories
        of an Android device
        '''
        result = self.execute_shell_command(f"find {remote_path} -type f -name *.jpg -o -name *.mp4")
        if not result:
            print("ERROR: Failed to list photos")
            return []

        return result.splitlines()  # Return as a list of file paths


    def stat_photos(self, remote_path='/sdcard/DCIM/Camera'):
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

#-------------------------------------------------------------------------------

if __name__ == '__main__':
    sys.exit(main())
