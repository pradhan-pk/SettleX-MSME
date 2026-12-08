package contracts

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"time"

	"github.com/hyperledger/fabric-contract-api-go/v2/contractapi"
)

const (
	fxCollection    = "collectionCitiExporterFX"
	invoiceKeyScope = "INV"
)

// ExportInvoice represents the tokenized RWA receivable stored on-chain (YugabyteDB world state).
type ExportInvoice struct {
	DocType          string  `json:"doc_type"`
	InvoiceKey       string  `json:"invoice_key"`
	ExporterGSTIN    string  `json:"exporter_gstin"`
	ShippingBillNo   string  `json:"shipping_bill_no"`
	InvoiceIRN       string  `json:"invoice_irn"`
	AmountUSD        float64 `json:"amount_usd"`
	MaturityDate     string  `json:"maturity_date"` // ISO-8601 YYYY-MM-DD
	Status           string  `json:"status"`        // MINTED | BIDDING_OPEN | FX_ESCROWED | INR_SETTLED_T0 | MATURED_CLOSED
	WinningBankMSP   string  `json:"winning_bank_msp"`
	WinningBidHash   string  `json:"winning_bid_hash"`
	SettledAmountINR float64 `json:"settled_amount_inr"`
	UPITransactionID string  `json:"upi_transaction_id"`
	CreatedAt        string  `json:"created_at"`
	UpdatedAt        string  `json:"updated_at"`
}

// PrivateFXBid holds sensitive commercial FX & discounting terms stored strictly in KeyDB / Private Data.
type PrivateFXBid struct {
	DocType     string  `json:"doc_type"`
	BidID       string  `json:"bid_id"`
	InvoiceKey  string  `json:"invoice_key"`
	BankMSP     string  `json:"bank_msp"`
	FXRateINR   float64 `json:"fx_rate_inr"`
	DiscountBps int     `json:"discount_bps"`
	BuyerName   string  `json:"buyer_name"`
	SubmittedAt string  `json:"submitted_at"`
}

type transientBidInput struct {
	BidID       string  `json:"bid_id"`
	FXRateINR   float64 `json:"fx_rate_inr"`
	DiscountBps int     `json:"discount_bps"`
	BuyerName   string  `json:"buyer_name"`
}

// Contract 1: RWA Export Invoice Tokenization & Anti-Double-Pledge Registry
type InvoiceRWAContract struct {
	contractapi.Contract
}

// Contract 2: Confidential Multi-Bank FX & Discounting Auction (KeyDB PDC)
type ConfidentialFXContract struct {
	contractapi.Contract
}

// Contract 3: Atomic DvP/PvP Escrow & NPCI T+0 Settlement Finality
type AtomicSettlementContract struct {
	contractapi.Contract
}

func txTimestamp(ctx contractapi.TransactionContextInterface) (string, error) {
	ts, err := ctx.GetStub().GetTxTimestamp()
	if err != nil {
		return "", fmt.Errorf("failed to get tx timestamp: %w", err)
	}
	return time.Unix(ts.Seconds, int64(ts.Nanos)).UTC().Format(time.RFC3339), nil
}

func makeInvoiceKey(ctx contractapi.TransactionContextInterface, gstin, shippingBillNo, irn string) (string, error) {
	return ctx.GetStub().CreateCompositeKey(invoiceKeyScope, []string{gstin, shippingBillNo, irn})
}

func readInvoice(ctx contractapi.TransactionContextInterface, key string) (*ExportInvoice, error) {
	raw, err := ctx.GetStub().GetState(key)
	if err != nil {
		return nil, fmt.Errorf("failed to read invoice from world state: %w", err)
	}
	if raw == nil {
		return nil, fmt.Errorf("invoice not found for key %s", key)
	}
	var inv ExportInvoice
	if err := json.Unmarshal(raw, &inv); err != nil {
		return nil, fmt.Errorf("failed to unmarshal invoice: %w", err)
	}
	return &inv, nil
}

// -------------------- 1. InvoiceRWAContract --------------------

// MintExportInvoice tokenizes a verified GST e-Invoice + Customs Shipping Bill as an RWA.
func (c *InvoiceRWAContract) MintExportInvoice(
	ctx contractapi.TransactionContextInterface,
	gstin string,
	shippingBillNo string,
	irn string,
	amountUSD float64,
	maturityDate string,
) (*ExportInvoice, error) {
	if gstin == "" || shippingBillNo == "" || irn == "" || amountUSD <= 0 {
		return nil, fmt.Errorf("invalid invoice parameters")
	}

	key, err := makeInvoiceKey(ctx, gstin, shippingBillNo, irn)
	if err != nil {
		return nil, err
	}

	existing, err := ctx.GetStub().GetState(key)
	if err != nil {
		return nil, err
	}
	if existing != nil {
		return nil, fmt.Errorf("DOUBLE_PLEDGE_DETECTED: invoice %s/%s/%s is already tokenized", gstin, shippingBillNo, irn)
	}

	now, err := txTimestamp(ctx)
	if err != nil {
		return nil, err
	}

	inv := &ExportInvoice{
		DocType:        "export_invoice",
		InvoiceKey:     fmt.Sprintf("%s:%s:%s", gstin, shippingBillNo, irn),
		ExporterGSTIN:  gstin,
		ShippingBillNo: shippingBillNo,
		InvoiceIRN:     irn,
		AmountUSD:      amountUSD,
		MaturityDate:   maturityDate,
		Status:         "MINTED",
		CreatedAt:      now,
		UpdatedAt:      now,
	}

	payload, err := json.Marshal(inv)
	if err != nil {
		return nil, err
	}
	if err := ctx.GetStub().PutState(key, payload); err != nil {
		return nil, err
	}
	return inv, nil
}

// GetInvoice retrieves a single tokenized export receivable.
func (c *InvoiceRWAContract) GetInvoice(
	ctx contractapi.TransactionContextInterface,
	gstin string,
	shippingBillNo string,
	irn string,
) (*ExportInvoice, error) {
	key, err := makeInvoiceKey(ctx, gstin, shippingBillNo, irn)
	if err != nil {
		return nil, err
	}
	return readInvoice(ctx, key)
}

// GetAllInvoices returns all minted RWA export receivables on the channel.
func (c *InvoiceRWAContract) GetAllInvoices(ctx contractapi.TransactionContextInterface) ([]*ExportInvoice, error) {
	iter, err := ctx.GetStub().GetStateByPartialCompositeKey(invoiceKeyScope, []string{})
	if err != nil {
		return nil, err
	}
	defer iter.Close()

	var invoices []*ExportInvoice
	for iter.HasNext() {
		kv, err := iter.Next()
		if err != nil {
			return nil, err
		}
		var inv ExportInvoice
		if err := json.Unmarshal(kv.Value, &inv); err != nil {
			return nil, err
		}
		invoices = append(invoices, &inv)
	}
	return invoices, nil
}

// -------------------- 2. ConfidentialFXContract --------------------

// SubmitPrivateBid stores a confidential FX & discounting bid in KeyDB Private Data.
// Expects transient map key "bid" containing JSON: {"bid_id","fx_rate_inr","discount_bps","buyer_name"}.
func (c *ConfidentialFXContract) SubmitPrivateBid(
	ctx contractapi.TransactionContextInterface,
	gstin string,
	shippingBillNo string,
	irn string,
) (string, error) {
	key, err := makeInvoiceKey(ctx, gstin, shippingBillNo, irn)
	if err != nil {
		return "", err
	}

	inv, err := readInvoice(ctx, key)
	if err != nil {
		return "", err
	}
	if inv.Status != "MINTED" && inv.Status != "BIDDING_OPEN" {
		return "", fmt.Errorf("invoice is in status %s; bidding closed", inv.Status)
	}

	transientMap, err := ctx.GetStub().GetTransient()
	if err != nil {
		return "", fmt.Errorf("failed to read transient map: %w", err)
	}
	rawBid, ok := transientMap["bid"]
	if !ok || len(rawBid) == 0 {
		return "", fmt.Errorf("missing required transient field 'bid' for private KeyDB storage")
	}

	var input transientBidInput
	if err := json.Unmarshal(rawBid, &input); err != nil {
		return "", fmt.Errorf("invalid transient bid JSON: %w", err)
	}
	if input.BidID == "" || input.FXRateINR <= 0 {
		return "", fmt.Errorf("bid_id and positive fx_rate_inr are required")
	}

	mspID, err := ctx.GetClientIdentity().GetMSPID()
	if err != nil {
		return "", err
	}
	now, err := txTimestamp(ctx)
	if err != nil {
		return "", err
	}

	bid := PrivateFXBid{
		DocType:     "private_fx_bid",
		BidID:       input.BidID,
		InvoiceKey:  inv.InvoiceKey,
		BankMSP:     mspID,
		FXRateINR:   input.FXRateINR,
		DiscountBps: input.DiscountBps,
		BuyerName:   input.BuyerName,
		SubmittedAt: now,
	}

	bidBytes, err := json.Marshal(bid)
	if err != nil {
		return "", err
	}

	// Lite Peer writes this directly to KeyDB; Committing Peer batch-commits private state & hash
	if err := ctx.GetStub().PutPrivateData(fxCollection, input.BidID, bidBytes); err != nil {
		return "", fmt.Errorf("failed to write private FX bid to KeyDB collection: %w", err)
	}

	if inv.Status == "MINTED" {
		inv.Status = "BIDDING_OPEN"
		inv.UpdatedAt = now
		invBytes, err := json.Marshal(inv)
		if err != nil {
			return "", err
		}
		if err := ctx.GetStub().PutState(key, invBytes); err != nil {
			return "", err
		}
	}

	sum := sha256.Sum256(bidBytes)
	return hex.EncodeToString(sum[:]), nil
}

// ReadPrivateBid retrieves a confidential FX quote (authorized collection members only).
func (c *ConfidentialFXContract) ReadPrivateBid(
	ctx contractapi.TransactionContextInterface,
	bidID string,
) (*PrivateFXBid, error) {
	raw, err := ctx.GetStub().GetPrivateData(fxCollection, bidID)
	if err != nil {
		return nil, fmt.Errorf("failed to read private bid: %w", err)
	}
	if raw == nil {
		return nil, fmt.Errorf("private bid %s not found", bidID)
	}
	var bid PrivateFXBid
	if err := json.Unmarshal(raw, &bid); err != nil {
		return nil, err
	}
	return &bid, nil
}

// -------------------- 3. AtomicSettlementContract --------------------

// AcceptBidAndLockEscrow locks the winning confidential bid and computes net INR disbursement.
func (c *AtomicSettlementContract) AcceptBidAndLockEscrow(
	ctx contractapi.TransactionContextInterface,
	gstin string,
	shippingBillNo string,
	irn string,
	bidID string,
) (*ExportInvoice, error) {
	key, err := makeInvoiceKey(ctx, gstin, shippingBillNo, irn)
	if err != nil {
		return nil, err
	}

	inv, err := readInvoice(ctx, key)
	if err != nil {
		return nil, err
	}
	if inv.Status != "BIDDING_OPEN" {
		return nil, fmt.Errorf("cannot lock escrow from status %s", inv.Status)
	}

	rawBid, err := ctx.GetStub().GetPrivateData(fxCollection, bidID)
	if err != nil || rawBid == nil {
		return nil, fmt.Errorf("winning private bid %s unavailable: %v", bidID, err)
	}

	var bid PrivateFXBid
	if err := json.Unmarshal(rawBid, &bid); err != nil {
		return nil, err
	}
	if bid.InvoiceKey != inv.InvoiceKey {
		return nil, fmt.Errorf("bid %s does not belong to invoice %s", bidID, inv.InvoiceKey)
	}

	now, err := txTimestamp(ctx)
	if err != nil {
		return nil, err
	}

	// Net INR payout after discounting spread (keeps exact FX rate & buyer PII confidential)
	discountFactor := 1.0 - (float64(bid.DiscountBps) / 10000.0)
	netINR := inv.AmountUSD * bid.FXRateINR * discountFactor
	bidHash := sha256.Sum256(rawBid)

	inv.Status = "FX_ESCROWED"
	inv.WinningBankMSP = bid.BankMSP
	inv.WinningBidHash = hex.EncodeToString(bidHash[:])
	inv.SettledAmountINR = netINR
	inv.UpdatedAt = now

	invBytes, err := json.Marshal(inv)
	if err != nil {
		return nil, err
	}
	if err := ctx.GetStub().PutState(key, invBytes); err != nil {
		return nil, err
	}
	return inv, nil
}

// ConfirmUPIDisbursement records NPCI UPI/IMPS/e-Rupee T+0 settlement finality.
func (c *AtomicSettlementContract) ConfirmUPIDisbursement(
	ctx contractapi.TransactionContextInterface,
	gstin string,
	shippingBillNo string,
	irn string,
	upiTransactionID string,
) (*ExportInvoice, error) {
	if upiTransactionID == "" {
		return nil, fmt.Errorf("upi_transaction_id is required")
	}
	key, err := makeInvoiceKey(ctx, gstin, shippingBillNo, irn)
	if err != nil {
		return nil, err
	}
	inv, err := readInvoice(ctx, key)
	if err != nil {
		return nil, err
	}
	if inv.Status != "FX_ESCROWED" {
		return nil, fmt.Errorf("invoice must be FX_ESCROWED before UPI settlement (current: %s)", inv.Status)
	}

	now, err := txTimestamp(ctx)
	if err != nil {
		return nil, err
	}

	inv.Status = "INR_SETTLED_T0"
	inv.UPITransactionID = upiTransactionID
	inv.UpdatedAt = now

	invBytes, err := json.Marshal(inv)
	if err != nil {
		return nil, err
	}
	if err := ctx.GetStub().PutState(key, invBytes); err != nil {
		return nil, err
	}
	return inv, nil
}

// SettleMaturity closes and burns the RWA obligation once the overseas buyer pays Citi Nostro.
func (c *AtomicSettlementContract) SettleMaturity(
	ctx contractapi.TransactionContextInterface,
	gstin string,
	shippingBillNo string,
	irn string,
) (*ExportInvoice, error) {
	key, err := makeInvoiceKey(ctx, gstin, shippingBillNo, irn)
	if err != nil {
		return nil, err
	}
	inv, err := readInvoice(ctx, key)
	if err != nil {
		return nil, err
	}
	if inv.Status != "INR_SETTLED_T0" {
		return nil, fmt.Errorf("invoice must be INR_SETTLED_T0 before maturity closure (current: %s)", inv.Status)
	}

	now, err := txTimestamp(ctx)
	if err != nil {
		return nil, err
	}

	inv.Status = "MATURED_CLOSED"
	inv.UpdatedAt = now

	invBytes, err := json.Marshal(inv)
	if err != nil {
		return nil, err
	}
	if err := ctx.GetStub().PutState(key, invBytes); err != nil {
		return nil, err
	}
	return inv, nil
}