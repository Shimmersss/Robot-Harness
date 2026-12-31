#!/usr/bin/env bash
# 云端录像使用与运行时相同版本的 NVIDIA 图形库，仅解包到专用临时目录。
set -eu
mkdir -p temp-cache/egl
cd temp-cache/egl
driver=$(nvidia-smi --query-gpu=driver_version --format=csv,noheader | head -1)
family=${driver%%.*}
for component in gl encode; do
 pkg="libnvidia-$component-$family"
 version=$(apt-cache madison "$pkg" | awk -v v="$driver-" 'index($3,v)==1 {print $3;exit}')
 test -n "$version"
 apt-get download "$pkg=$version"
 archive=$(find . -maxdepth 1 -name "${pkg}_*.deb" -print -quit)
 test -n "$archive"
 dpkg-deb -x "$archive" .
 rm -f "$archive"
done
test -s usr/share/glvnd/egl_vendor.d/10_nvidia.json
export LD_LIBRARY_PATH="$PWD/usr/lib/x86_64-linux-gnu:${LD_LIBRARY_PATH-}"
ffmpeg -hide_banner -loglevel error -nostdin -f lavfi -i testsrc=size=1024x512:rate=20 -t 0.6 -c:v h264_nvenc -preset p4 -tune hq -rc vbr -cq 19 -b:v 0 -g 20 -pix_fmt yuv420p -f null -
echo "图形库已就绪 $driver"
