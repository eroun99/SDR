#!/usr/bin/env python3
"""벤더 XSA의 sys_ps7 설정 중 보드 고유 항목(DDR/MIO/PS 주변장치)만 Tcl preset으로 추출
usage: python3 extract_ps7_preset.py <vendor.xsa> plutosky_ps7_preset.tcl
"""
import html
import re
import sys
import zipfile

xsa, out = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(xsa) as z:
    hwh = [n for n in z.namelist() if n.endswith(".hwh") and "interconnect" not in n][0]
    text = z.read(hwh).decode("utf-8")

blk = re.search(r'<MODULE[^>]*MODTYPE="processing_system7"[^>]*>(.*?)</PARAMETERS>',
                text, re.S).group(1)
params = re.findall(r'<PARAMETER NAME="(PCW_[A-Z0-9_]+)" VALUE="([^"]*)"', blk)

# 보드에 종속된 항목만 남긴다 (FCLK/HP/IRQ/EMIO/SPI는 ADI 스크립트가 설정)
KEEP = re.compile(r"^PCW_(UIPARAM_DDR_|PRESET_BANK[01]_VOLTAGE|CRYSTAL_PERIPHERAL_FREQMHZ|"
                  r"APU_PERIPHERAL_FREQMHZ|(QSPI|ENET0|SD0|UART1|USB0|GPIO_MIO|USB_RESET|ENET_RESET)_)")
# 계산값/읽기전용 항목은 제외
DROP = re.compile(r"(_BASEADDR|_HIGHADDR|_HIGHADDRESS|DIVISOR\d?|_CLKSRC|_ACT_.*)$")

lines = ["# auto-generated from vendor XSA by extract_ps7_preset.py",
         "set_property -dict [list \\"]
for name, value in params:
    value = html.unescape(value)
    if not KEEP.match(name) or DROP.search(name) or "<Select>" in value:
        continue
    lines.append(f"  CONFIG.{name} {{{value}}} \\")
lines.append("] [get_bd_cells sys_ps7]")

with open(out, "w", encoding="utf-8") as f:
    f.write("\n".join(lines) + "\n")
print(f"{len(lines) - 3} parameters -> {out}")
