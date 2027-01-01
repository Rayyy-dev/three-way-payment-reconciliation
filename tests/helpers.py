from datetime import date

from reconcile.payers import PayerDirectory
from reconcile.records import Deposit, Remittance

PAYERS = PayerDirectory({"alpha": ["Alpha Health Plan", "ALPHA HP"], "beta": ["Beta Insurance"]})
ISA = (f"ISA*00*{'':10}*00*{'':10}*ZZ*{'SENDER':15}*ZZ*{'RECEIVER':15}"
       "*261102*0900*^*00501*000000007*0*T*:~")


def remittance(key, amount, day=10, trace="", payer="alpha"):
    return Remittance(key, payer, trace, amount, date(2026, 11, day))


def deposit(key, amount, day=10, trace="", payer="alpha"):
    return Deposit(key, payer, trace, amount, date(2026, 11, day))


def edi(*segments, control="0001"):
    """One balanced interchange around the given segments, which start at BPR."""
    return (ISA + "GS*HP*S*R*20261102*0900*1*X*005010X221A1~" + f"ST*835*{control}~"
            + "".join(f"{segment}~" for segment in segments)
            + f"SE*{len(segments) + 2}*{control}~GE*1*1~IEA*1*000000007~")


PAYMENT = (
    "BPR*I*85*C*ACH*CCP*01*111*DA*222*1999*9*01*333*DA*444*20261102",
    "TRN*1*000123456*1999", "REF*EV*SECRETREF", "N1*PR*ALPHA HEALTH PLAN", "N3*1 MAIN ST",
    "N1*PE*REAL SUPPLIER*XX*1234567893", "LX*1", "CLP*ACCOUNT9*1*150*100*10*12*PAYERCLAIM1",
    "NM1*QC*1*DOE*JANE****MI*MEMBER77", "DTM*232*20261001", "SVC*HC:E1390:RR*150*100**1",
    "CAS*CO*45*40", "CAS*PR*2*10", "LQ*HE*N115", "PLB*1234567893*20261231*WO:ACCOUNT9*15",
)
