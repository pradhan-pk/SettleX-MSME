package main

import (
	"log"

	"github.com/hyperledger/fabric-contract-api-go/v2/contractapi"
	"settlex-cc/contracts"
)

func main() {
	chaincode, err := contractapi.NewChaincode(
		&contracts.InvoiceRWAContract{},
		&contracts.ConfidentialFXContract{},
		&contracts.AtomicSettlementContract{},
	)
	if err != nil {
		log.Panicf("error creating settlex-cc chaincode: %v", err)
	}

	if err := chaincode.Start(); err != nil {
		log.Panicf("error starting settlex-cc chaincode: %v", err)
	}
}