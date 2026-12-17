# Receipt recognition checks

Chim extracts possible payment details for staff review. A screenshot cannot establish that money settled or that the image is genuine. Verify payment in the receiving account. Never ask customers to send PINs, passwords, or one-time codes.

## Layouts checked against public guides

The two OCR workers were exercised on six embedded images from these guides. The PDFs and customer images are excluded from the repository. Automated tests use invented identifiers.

| Guide | What the scanner should do |
| --- | --- |
| [Alliedbankers PayMaya InstaPay walkthrough](https://www.alliedbankers.com.ph/docs/PayMaya%20Bank%20Transfer%20via%20Instapay.pdf#page=3), pages 3–4 | Distinguish the confirmation form from the sent transaction. Extract the ₱5 amount, date and reference independently of the ₱10 fee. A cropped example still needs a full-screen screenshot. |
| [BPI BizLink transfers](https://www.bpi.com.ph/content/dam/bau/sme-banking/bizlink/new-bpi-bizlink-faqs/user-manuals/New%20BizLink_Transfer_to_BPI_Accounts.pdf?download=true#page=54), pages 30, 51 and 54 | Exclude review, authorization, inquiry and processing screens even if they contain an amount or reference. Prefer transaction identifiers over beneficiary-entered references. |

## Additional field and status references

These sources inform synthetic tests. They do not establish that every version of each app has the same layout.

| Source | Recognition rule |
| --- | --- |
| [MariBank transfer status](https://www.maribank.ph/help-center/article/10308) | Treat in-progress transfers as incomplete. The two-column transfer result test uses a redacted layout based on the shop's example. |
| [GCash Express Send](https://help.gcash.com/hc/fil/articles/18323082557465-Scam-Protection) | Look for the receipt reference and preserve leading zeros across spaced number groups. |
| [BDO Pay transfer guide](https://www.bdo.com.ph/content/dam/bdounibank/en-ph/mcg-digital-marketing/bdo-network-bank/bdo-pay-infographics-pdf/PaanoMagSendMoneysaBDOPay2.pdf#page=1) | Distinguish the final success screen from the confirmation step. |
| [UnionBank release notes](https://www.unionbankph.com/corporate/the-portal/release-updates) | Prefer an explicit InstaPay reference when multiple IDs appear. |
| [Coins.ph payment requests](https://support.coins.ph/hc/en-us/articles/33407597261849-How-will-I-know-the-reference-number-of-my-payment-request) | Accept an invoice ID on a settled request. A request by itself is insufficient. |
| [PayPal status guide](https://pep.paypal.com/ph/cshelp/article/what-does-the-status-of-my-payment-or-money-request-mean-on-my-paypal-account-help668) | Flag held, unclaimed, denied and returned payments for review. |
| [Wise confirmation guide](https://wise.com/help/articles/2977946/how-do-i-download-a-transfer-confirmation) | Prefer the banking partner reference where present. PDF uploads remain outside the screenshot workflow. |

Run `python test_receipts.py` for the text and layout checks and `python test_shop.py` for ticket routing, duplicate handling and the private staff check. On the deployed bot, use **Apps → Check receipt** on the original upload inside an open ticket. The check does not add a payment record.
