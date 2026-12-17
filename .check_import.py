import sys
sys.path.insert(0, r"C:\Users\suraj\Desktop\firmware\backend")
import compiler
print("IMPORT OK")
print("boards:", sorted(compiler.BOARDS))
print("features:", sorted(compiler.FEATURES_BY_ID))
print("offsets:", compiler.FLASH_OFFSETS)
