#!/bin/bash

DEV="/dev/ttyUSB0"

#IMG="images/bl2-ram-uartdl.bin"
IMG="images/bl2-emmc-x1-400k.bin"

#FIP="images/u6plus-stock-fip-6.7.54.bin"
FIP="images/u6plus-stock-fip-6.7.63.bin"

echo "Trying to boot $IMG with FIP $FIP through $DEV..."
echo "(Power the device on now)" 

./bin/mtk_uartboot -s $DEV --aarch64 --brom-load-baudrate 115200 -p $IMG -f $FIP
#../bin/mtk_uartboot -s $DEV --aarch64 --brom-load-baudrate 115200 --bl2-load-baudrate 115200 -p $IMG -f $FIP

echo "Done."
