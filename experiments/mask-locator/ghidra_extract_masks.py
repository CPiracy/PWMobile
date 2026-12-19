# Ghidra post-script: decompile the XOR-key static constructors by name.
# Runs after the Il2CppDumper import preScript (names + string literals).
# Prints C pseudocode of ReceiveXorCrypto..cctor and NetworkLogic..cctor so the
# inbound key / outbound bootstrap constants can be read by name, not by content.
from ghidra.app.decompiler import DecompInterface
from ghidra.util.task import ConsoleTaskMonitor

TARGETS = ("ReceiveXorCrypto", "NetworkLogic")

decomp = DecompInterface()
decomp.openProgram(currentProgram)
monitor = ConsoleTaskMonitor()
fm = currentProgram.getFunctionManager()
for func in fm.getFunctions(True):
    name = func.getName()
    if ".cctor" not in name and "$$cctor" not in name and "cctor" not in name:
        continue
    if not any(t in name for t in TARGETS):
        continue
    res = decomp.decompileFunction(func, 120, monitor)
    print("==== %s @ %s ====" % (name, func.getEntryPoint()))
    if res and res.decompileCompleted():
        print(res.getDecompiledFunction().getC())
    else:
        print("decompile failed: %s" % (res.getErrorMessage() if res else "null"))
