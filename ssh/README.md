# Rescue process

- Reset with u8fixer tool:   ./run reset
- Start local DHCP server
- Boot through UART          ./uart-boot.sh
- Login with SSH             ssh ui@192.168.1.10
- Run the script             ./U6Rescue.sh
- Check if reboot works

# Get info

```bash 
cat /sys/block/mmcblk0/device/name
cat /sys/block/mmcblk0/device/date
cat /proc/ubnthal/system.info | grep -iE 'board|bom|rev'
cat /sys/block/mmcblk0/device/life_time
cat /sys/block/mmcblk0/device/pre_eol_info
```
# Reset over SSH

```bash 
syswrapper.sh restore-default
```

# To restore the ability to do a firmware update on a fixed device:

1. Replace /sbin/fwupdate with the original file in this directory.
2. Link fwupdate.real -> ubntbox

# Pre-Update Health Check

```bash 
# Check recent kernel logs and older system logs for storage/I/O errors
dmesg | grep -iE 'mmc|blk|I/O|cmd_err|timeout'
grep -iE 'mmc|blk|I/O|read-only' /var/log/messages

# Test if the persistent storage partition can write and delete a test file
touch /var/etc/persistent/test_rw && rm /var/etc/persistent/test_rw && echo "WRITABLE"
```
