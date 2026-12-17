"""Synthetic payment layouts. No customer data or network required."""
from cogs.receipts import parse_receipt, Scan, needs_status_check


def check_receipt_formats():
    compact = Scan([dict(text="1125", x=.04, y=.016)], 2.1)
    assert compact.resend_reason("image.png") is None
    assert compact.resend_reason("export.png")
    for digits, x, y in [("2968", .04, .01), ("1125", .42, .01), ("1125", .04, .2)]:
        assert Scan([dict(text=digits, x=x, y=y)], 2.1).resend_reason("image.png")
    cases = [
        # Provider layout notes in RECEIPTS.md. Identifiers here are synthetic.
        ("Sent money via InstaPay\nAmount\nPHP 120.00\nTransfer Fee: PHP 10.00\n"
         "Transaction Details\nDate 17 May 2026, 05:59PM\nReference ID 12AB34CD5678",
         12000, "PHP", "12AB34CD5678"),
        ("BPI BizLink\nTransaction is successful.\nACA-260101-112233-0001\nPay From Account\n"
         "Available Balance PHP 23,456.00\nBeneficiary Reference Number CLIENT123\n"
         "Amount PHP 245.00\nDone", 24500, "PHP", "ACA2601011122330001"),
        ("UnionBank\nTransfer successful\nReference No. INTERNAL987\nAmount PHP 510.00\n"
         "InstaPay Reference Number IP-012-345", 51000, "PHP", "IP012345"),
        ("Wise\nTransfer confirmation\nTransfer number 87654321\n"
         "Banking partner reference TR-998877\nAmount sent GBP 20.00", 2000, "GBP", "TR998877"),
        ("Coins.ph\nPayment request\nStatus: Paid\nAmount PHP 250.00\nInvoice ID INV-001234",
         25000, "PHP", "INV001234"),
        ("Sent via GCash\nTotal Amount\nSent\nPHP 1,000.00\nRef No.: 1234 567 123456",
         100000, "PHP", "1234567123456"),
        ("BDO Pay\nSuccess!\nRecipient: Example\nAmount PHP 80.00\nTransfer Fee PHP 10.00",
         8000, "PHP", None),
        ("MariBank\nTransfer Result\nTransfer SuccessfuI!\nTransfer Amount PHP 50.00\n"
         "Transfer Fee FREE\nTotal Amount PHP 50.00\nReference Number BC1000022223333\n"
         "Transaction Date & Time 17 Dec 2026, 18:30", 5000, "PHP", "BC1000022223333"),
        ("GoTyme Bank\nFunds Transfer\nAmount sent: PHP 1,250.00\nProcessing fee PHP 8.00\n"
         "Ref No. 1212 3434 5656", 125000, "PHP", "121234345656"),
        ("Mar1Bank\nTransfer to Alex\nP H P 165.00\n17 Dec 2026", 16500, "PHP", None),
        ("Union Bank\nInstaPay\nBeneficiary: Lee\nTransaction ID: AB/123456\n"
         "Amount PHP 2,000.50\nAvailable balance PHP 12,000.00", 200050, "PHP", "AB123456"),
        ("ShopeePay\nQR Payment\nMerchant: Shop\nTotal Paid ₱75.00\n"
         "Receipt No. QR-234567", 7500, "PHP", "QR234567"),
        ("GrabPay\nPayment completed\nAmount paid SGD 30.50\nCashback SGD 2.00", 3050, "SGD", None),
        ("PalawanPay\nMatagumpay na naipadala\nHalaga: ₱500.00\n"
         "Numero ng sanggunian: ABC-123456", 50000, "PHP", "ABC123456"),
        ("Western Union\nRemittance sent\nPrincipal amount USD 500.00\n"
         "Fee USD 5.00\nMTCN: 123 456 7890", 50000, "USD", "1234567890"),
        ("PhonePe\nPaid to Sam\n₹1,250.00\nUTR: 123456789012", 125000, "INR", "123456789012"),
        ("New provider\nBeneficiary: Sam\nStatus: Completed\n"
         "EUR 1.234,56\nEnd-to-end ID: EX_122345", 123456, "EUR", "EX122345"),
        ("Unknown Wallet\nPaid successfully\nAmount paid 125,50 EUR\n17.12.2026",
         12550, "EUR", None),
        ("Merchant: Cafe\nCard payment\nTotal paid 89.90 USD\nApproval code 123456",
         8990, "USD", "123456"),
        ("Transaction details\nReceived from Alex\nAmount received: THB 520.00\n"
         "RRN 987654321", 52000, "THB", "987654321"),
        ("QR Ph\nPayment successful\nAmount: ₱ 125.00\nService charge ₱ 2.00\n"
         "Trace No. 876543", 12500, "PHP", "876543"),
    ]
    for text, cents, currency, reference in cases:
        receipt = parse_receipt(text)
        assert receipt and (receipt.cents, receipt.currency, receipt.reference) == (
            cents, currency, reference), (text, receipt)
    for status in ("Failed", "Pending", "Reversed", "Refunded", "Declined", "Processing",
                   "Awaiting payment", "Canceled", "Unsuccessful", "Not completed", "In-Progress",
                   "In progress", "On hold", "Unclaimed", "Held", "Temporary hold", "Returned",
                   "Denied", "For authorization", "For verification", "Expired", "Voided"):
        raw = f"GCash\nTransaction details\nStatus: {status}\nPHP 500.00\nRef No 123456789"
        assert parse_receipt(raw) is None
        assert Scan([dict(text=raw, x=.1, y=.3)], 2).looks_like_receipt("image.png")
    for notice in ("Transfer to BPI Accounts is\nfor authorization.", "Create Inquiry",
                   "Please review and confirm your transaction details", "Transaction is for\nprocessing.",
                   "Please ensure all information is correct."):
        raw = f"BPI\nBank Transfer\nReference Number 123456789\nAmount PHP 65.00\n{notice}\nDone"
        assert needs_status_check(raw) and parse_receipt(raw) is None
    for raw in ("Available balance PHP 30,000.00\nMariBank",
                "PayPal\nPayment request\nAmount USD 500\nReference ID 123456",
                "Confirm transfer\nRecipient Alex\nPHP 300\nDec 15, 2026",
                "Bank account\nBalance PHP 500\nDec 15, 2026",
                "Payment due\nInvoice No 1234567\nAmount EUR 30\n15/12/2026"):
        assert parse_receipt(raw) is None, raw
    print("Bank, wallet, card, QR, remittance and incomplete payment checks passed")


if __name__ == "__main__":
    check_receipt_formats()
