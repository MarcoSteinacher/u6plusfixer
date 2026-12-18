# Set up networking (if not done yet)
# ip addr add 192.168.1.2/24 dev enp0s25

MAC=new
MAC=E43883E773B4
#MAC=D8B3707663A5
#MAC=D8B3707706DD
#MAC=D8B3707E2385
#MAC=E43883E74234
#MAC=D8B370E9925E
#MAC=D8B370766531

SDEV=/dev/ttyUSB0
EDEV=enp0s25
TS=$(date +%Y%m%d-%H%M%S)

if [ -z "$(which python | grep "u6plusfixer/.venv")" ] ; then
    echo "Activating .venv"
    source .venv/bin/activate
fi

if [ "$1" == "diag" ] ; then
    # Grab serial output on boot
    mkdir -p diagnose/$MAC
    LOGFILE=diagnose/$MAC/$TS-boot.log
    grabserial -d $SDEV -t | tee $LOGFILE
    [ -s $LOGFILE ] || rm $LOGFILE
fi

if [ "$1" == "replaceboot" ] ; then
    # Just replace BL2 and FIP
    ./run-fix.sh --mode ReplaceBoot --com-port $SDEV --adapter $EDEV
fi
if [ "$1" == "fip" ] ; then
    # Just repair the FIP
    ./run-fix.sh --mode RepairFIP --com-port $SDEV --adapter $EDEV
fi
if [ "$1" == "fix-slow" ] ; then
    # Try the fix (slow)
    ./run-fix.sh --mode Fix --speed slow --com-port $SDEV --adapter $EDEV
fi
if [ "$1" == "fix" ] ; then
    # Try the fix
    ./run-fix.sh --mode Fix --factory-reset --com-port $SDEV --adapter $EDEV
fi
if [ "$1" == "reset" ] ; then
    # Try the fix
    ./run-fix.sh --mode Reset --com-port $SDEV --adapter $EDEV
fi

if [ "$1" == "" ] ; then
    echo "Commands: diag, fip, replaceboot, fix, reset"
fi
