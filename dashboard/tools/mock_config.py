"""Write a settings file for the checks: the example settings plus a dozen market symbols.
Usage: python tools/mock_config.py /path/to/config.yaml   (run from the dashboard folder)"""
import re, sys
s=open('config.example.yaml').read()
names={"^GSPC":"S&P 500","ZC=F":"Corn","LE=F":"Live cattle","BTC-USD":"Bitcoin"}
syms=["^GSPC","^DJI","^IXIC","ZC=F","ZS=F","LE=F","CL=F","GC=F","BTC-USD","AAPL","SPY","BADONE"]
block="markets:\n  symbols:\n"+"".join(f'    - {{symbol: "{x}", name: "{names.get(x,x)}"}}\n' for x in syms)+'  times: ["08:00", "12:00", "15:30"]\n  seconds: 12\n  headlines: true\n\n'
s2=re.sub(r"(?ms)^markets:.*?^news:", block+"news:", s, count=1)
assert s2!=s
open(sys.argv[1],'w').write(s2)
