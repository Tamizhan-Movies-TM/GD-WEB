# Privacy policy: Tamizhan Colab script

Last updated: 1 January 2027

This policy covers the `tamizhan_v9.5.py` script in this folder and the Google
sign-in it uses. The script runs in your own Google Colab notebook.

## What it can access

With your permission, the script gets full access to your Google Drive
(`https://www.googleapis.com/auth/drive`). It uses this access to:

- find the files and folders you choose, and read their names and sizes
- download the files you choose to your Colab session
- create folders and upload the finished files to your Drive
- replace a Drive file with its fixed version, in the menus that say so

It does not delete files from your Drive.

## Where your data goes

- Files are processed in your own temporary Colab session.
- The script sends your Drive data only to Google's own services.
- It has no server, analytics or advertising. The developer does not receive
  your files, file names, account details or login.
- If you paste a download link, the script contacts that website to download
  the file, as a browser would.

Your Google data is not sold, shared with others, or used for advertising or to
train AI models.

## Your login

The Google login values are stored only where you save them, in your own Colab
Secrets. They are not stored in this repository. During a session they are kept
in memory, and they are gone when the session ends.

## Removing access

- Remove the app at <https://myaccount.google.com/permissions>.
- Delete `GD_CLIENT_ID`, `GD_CLIENT_SECRET` and `GD_REFRESH_TOKEN` from your
  Colab Secrets.

Files already in your Drive stay there until you delete them.

## Questions

Open an issue at <https://github.com/Tamizhan-Movies-TM/GD-WEB/issues>.
