sed -i '/\/sbin\/logread/ { /\/var\/log\/messages/d }' /etc/inittab
init -q
umount /dev/mmcblk0p10

ext_csd=$(cut -c536-539 /sys/kernel/debug/mmc0/mmc0:0001/ext_csd)
if echo "$ext_csd" | grep -q '^[0-9]\+b0$'; then
    echo "=== WARNING EXTCSD:0xb ==="
fi

# Boost the eMMC pin drive strength in memory
devmem 0x11C10000 32 0x0C249249

# Unload and reload the storage controller driver without rebooting
echo 11230000.mmc > /sys/bus/platform/drivers/mtk-msdc/unbind
sleep 5
echo 11230000.mmc > /sys/bus/platform/drivers/mtk-msdc/bind
sleep 5

if [ -e "/sys/kernel/debug/mmc0/mmc0:0001/status" ]; then
    echo "Recovered"
    cat /sys/kernel/debug/mmc0/mmc0\:0001/ext_csd |cut -c536-539
    #/usr/bin/syswrapper.sh upgrade https://dl.ui.com/unifi/firmware/UAPL6/6.7.23.15610/BZ.MT7981_6.7.23+15610.250707.1401.bin
    /usr/bin/syswrapper.sh upgrade https://dl.ui.com/unifi/firmware/UAPL6/6.7.63.15909/BZ.MT7981_6.7.63+15909.261209.0158.bin
else
    echo "Failed to recover eMMC"
fi

