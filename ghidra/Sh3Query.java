// Small query interface for headless Ghidra (run through ghidra/gq.py).
// Script arguments, each one command:
//   decomp:ADDR          C decompilation of the function containing ADDR
//   dis:ADDR[:N]         N instructions from ADDR (default 40)
//   xrefs:ADDR           references to ADDR (from address, type, containing function)
//   func:ADDR            containing function: name, entry, body range
//   rename:ADDR:NAME     name the function at/containing ADDR (saved in the project)
//   comment:ADDR:TEXT    plate comment at ADDR (saved)
//   find:HEXBYTES        addresses where the byte pattern occurs (first 50)
//   seed:FILE            disassemble + create functions at the hex addresses in FILE ("addr [name]" per line)
//@category SH3
import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.CodeUnit;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.Instruction;
import ghidra.program.model.symbol.Reference;
import ghidra.program.model.symbol.SourceType;

public class Sh3Query extends GhidraScript {
    private void out(String s) {
        System.out.println("@@ " + s.replace("\n", "\n@@ "));
    }

    private Function funcAt(Address a) {
        Function f = getFunctionContaining(a);
        if (f == null) {
            f = createFunction(a, null);
        }
        return f;
    }

    @Override
    public void run() throws Exception {
        for (String arg : getScriptArgs()) {
            String[] p = arg.split(":", 3);
            boolean noAddr = p[0].equals("scalar") || p[0].equals("find") || p[0].equals("seed");
            Address a = p.length > 1 && !noAddr ? toAddr(p[1]) : null;
            out("== " + arg);
            switch (p[0]) {
                case "decomp": {
                    Function f = funcAt(a);
                    if (f == null) { out("no function"); break; }
                    DecompInterface d = new DecompInterface();
                    d.openProgram(currentProgram);
                    DecompileResults r = d.decompileFunction(f, 120, monitor);
                    out(r.decompileCompleted() ? r.getDecompiledFunction().getC() : "failed: " + r.getErrorMessage());
                    d.dispose();
                    break;
                }
                case "dis": {
                    int n = p.length > 2 ? Integer.parseInt(p[2]) : 40;
                    Instruction ins = getInstructionAt(a);
                    if (ins == null) { disassemble(a); ins = getInstructionAt(a); }
                    for (int i = 0; i < n && ins != null; i++, ins = ins.getNext()) {
                        out(ins.getAddress() + "  " + ins);
                    }
                    break;
                }
                case "xrefs": {
                    int n = 0;
                    for (Reference r : getReferencesTo(a)) {
                        Function f = getFunctionContaining(r.getFromAddress());
                        out(r.getFromAddress() + "  " + r.getReferenceType() + "  " + (f == null ? "-" : f.getName()));
                        n++;
                    }
                    out(n + " references");
                    break;
                }
                case "func": {
                    Function f = funcAt(a);
                    out(f == null ? "no function" : f.getName() + " entry " + f.getEntryPoint() + " body " + f.getBody());
                    break;
                }
                case "rename": {
                    Function f = funcAt(a);
                    if (f != null) { f.setName(p[2], SourceType.USER_DEFINED); out("renamed " + f.getEntryPoint()); }
                    break;
                }
                case "comment": {
                    setPlateComment(a, p[2]);
                    out("ok");
                    break;
                }
                case "find": {
                    String hex = p[1];
                    byte[] b = new byte[hex.length() / 2];
                    for (int i = 0; i < b.length; i++) b[i] = (byte) Integer.parseInt(hex.substring(2 * i, 2 * i + 2), 16);
                    for (Address x : findBytes(currentProgram.getMinAddress(), toPattern(b), 50)) out(x.toString());
                    break;
                }
                case "scalar": {   // scalar:VALUE[-VALUE2]  instructions with an immediate operand in the range
                    String[] r = p[1].split("-");
                    long lo = Long.decode(r[0]), hi = r.length > 1 ? Long.decode(r[1]) : lo;
                    int n = 0;
                    for (Instruction ins : currentProgram.getListing().getInstructions(true)) {
                        for (int k = 0; k < ins.getNumOperands(); k++) {
                            ghidra.program.model.scalar.Scalar sc = ins.getScalar(k);
                            if (sc != null && sc.getUnsignedValue() >= lo && sc.getUnsignedValue() <= hi) {
                                Function f = getFunctionContaining(ins.getAddress());
                                out(ins.getAddress() + "  " + ins + "  " + (f == null ? "-" : f.getName()));
                                n++;
                            }
                        }
                    }
                    out(n + " hits");
                    break;
                }
                case "seed": {
                    int n = 0;
                    for (String line : java.nio.file.Files.readAllLines(java.nio.file.Path.of(arg.substring(5)))) {
                        String[] w = line.trim().split("\\s+");
                        if (w[0].isEmpty()) continue;
                        Address x = toAddr(w[0]);
                        disassemble(x);
                        Function f = getFunctionAt(x);
                        if (f == null) f = createFunction(x, w.length > 1 ? w[1] : null);
                        else if (w.length > 1) f.setName(w[1], SourceType.USER_DEFINED);
                        if (f != null) n++;
                    }
                    out(n + " functions seeded");
                    break;
                }
                default:
                    out("unknown command " + p[0]);
            }
        }
    }

    private static String toPattern(byte[] b) {
        StringBuilder s = new StringBuilder();
        for (byte x : b) s.append(String.format("\\x%02x", x & 0xFF));
        return s.toString();
    }
}
