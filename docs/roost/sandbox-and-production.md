<!-- roost-guide-version: 1 -->
# Sandbox and production

Read `APP_ENV` to tell whether the app is running in production, sandbox, or dev.

Sandbox normally holds a copy of real production data. Treat that data as real. Sandbox has no
internet access unless the project enables it. When internet access is enabled, the app must still
hold back actions that reach the outside world, including sending messages, making payments, and
writing to external systems. Keep these restrictions in the app's code and check `APP_ENV` before
taking an external action.

Data never flows from sandbox back to production. Production changes go through a release.

When saving a file, write it to a temporary name in the same directory, flush and sync the file,
then rename it atomically to its final name. Sync the directory before reporting that the save
succeeded. A snapshot can capture the filesystem at any point, just like a power cut.
