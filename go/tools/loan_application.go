// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.
package tools

import (
	"encoding/json"
	"fmt"
	"log"
	"strconv"
	"strings"

	"github.com/openMF/mcp-mifosx/go/adapter"
)

// loanApplicationTool defines one POST /loans tool for a borrower type.
// Legacy schedule and pricing inputs are optional constraints on the product.
func loanApplicationTool(name, kind, owner string) BaseToolDef {
	return BaseToolDef{
		Name: name, Description: "Submit a loan application (" + kind + ") using the selected product's fixed interest and repayment terms.",
		Method: "POST", EndpointURL: "loans",
		Params: []ToolParam{
			{Name: owner, Type: "number", Required: true, IsBodyVar: true},
			{Name: "productId", Type: "number", Required: true, IsBodyVar: true},
			{Name: "principal", Type: "number", Required: true, IsBodyVar: true},
			{Name: "submittedOnDate", Type: "string", Required: true, IsBodyVar: true},
			{Name: "expectedDisbursementDate", Type: "string", Description: "Defaults to submittedOnDate", IsBodyVar: true},
			{Name: "dateFormat", Type: "string", Description: "Format of both dates (default yyyy-MM-dd)", IsBodyVar: true},
			{Name: "locale", Type: "string", Description: "Fineract locale (default en)", IsBodyVar: true},
			{Name: "loanTermFrequency", Type: "number", Description: "Must match the product if supplied", IsBodyVar: true},
			{Name: "loanTermFrequencyType", Type: "number", Description: "Must match the product if supplied", IsBodyVar: true},
			{Name: "repaymentEvery", Type: "number", Description: "Must match the product if supplied", IsBodyVar: true},
			{Name: "repaymentFrequencyType", Type: "number", Description: "Must match the product if supplied", IsBodyVar: true},
			{Name: "amortizationType", Type: "number", Description: "Must match the product if supplied", IsBodyVar: true},
			{Name: "interestType", Type: "number", Description: "Must match the product if supplied", IsBodyVar: true},
			{Name: "interestCalculationPeriodType", Type: "number", Description: "Must match the product if supplied", IsBodyVar: true},
			{Name: "transactionProcessingStrategyId", Type: "number", Description: "Deprecated. The product strategy code always applies.", IsBodyVar: true},
		},
		prepareBody: func(client *adapter.FineractClient, body map[string]any) error {
			query := map[string]string{"templateType": kind}
			for _, field := range []string{owner, "productId"} {
				id, ok := body[field].(float64)
				if !ok || id <= 0 || id >= 1<<53 || id != float64(int64(id)) {
					return fmt.Errorf("%s must be a positive integer", field)
				}
				query[field] = strconv.FormatInt(int64(id), 10)
			}
			if principal, ok := body["principal"].(float64); !ok || principal <= 0 {
				return fmt.Errorf("principal must be positive")
			}
			if _, supplied := body["expectedDisbursementDate"]; !supplied {
				body["expectedDisbursementDate"] = body["submittedOnDate"]
			}
			for _, field := range []string{"submittedOnDate", "expectedDisbursementDate", "dateFormat", "locale"} {
				if date, _ := body[field].(string); strings.TrimSpace(date) == "" {
					return fmt.Errorf("%s is required", field)
				}
			}

			if _, supplied := body["transactionProcessingStrategyId"]; supplied {
				log.Print("transactionProcessingStrategyId is deprecated. Using the loan product strategy code.")
				delete(body, "transactionProcessingStrategyId")
			}

			// Fineract can select terms based on the borrower's loan cycle.
			data, err := client.DoRequest("GET", "loans/template", nil, query)
			if err != nil {
				return fmt.Errorf("could not load loan product %s template: %w", query["productId"], err)
			}
			body["loanType"] = kind
			return applyLoanTemplate(body, data)
		},
	}
}

// An option ID of zero is valid, as is a zero interest rate.
type loanOption struct {
	ID *int `json:"id"`
}

// applyLoanTemplate fills the application from the borrower-specific template.
// Return an error before submission if terms are missing or conflict with the request.
func applyLoanTemplate(body map[string]any, data []byte) error {
	var terms struct {
		ProductID                         int64
		TermFrequency                     int
		TermPeriodFrequencyType           loanOption
		NumberOfRepayments                int
		RepaymentEvery                    int
		RepaymentFrequencyType            loanOption
		InterestRatePerPeriod             json.Number
		InterestType                      loanOption
		InterestCalculationPeriodType     loanOption
		AmortizationType                  loanOption
		TransactionProcessingStrategyCode string
		IsLoanProductLinkedToFloatingRate bool
		IsFloatingInterestRate            bool
	}
	if err := json.Unmarshal(data, &terms); err != nil {
		return fmt.Errorf("invalid loan template: %w", err)
	}
	if float64(terms.ProductID) != body["productId"] {
		return fmt.Errorf("loan template does not match the requested product")
	}
	if terms.IsLoanProductLinkedToFloatingRate || terms.IsFloatingInterestRate {
		return fmt.Errorf("floating-rate loan products are not supported")
	}
	if terms.TermFrequency <= 0 || terms.NumberOfRepayments <= 0 || terms.RepaymentEvery <= 0 {
		return fmt.Errorf("loan template has no valid repayment schedule")
	}
	rate, err := terms.InterestRatePerPeriod.Float64()
	if err != nil {
		return fmt.Errorf("invalid loan template interestRatePerPeriod: %w", err)
	}
	if rate < 0 {
		return fmt.Errorf("loan template interestRatePerPeriod must not be negative")
	}
	if strings.TrimSpace(terms.TransactionProcessingStrategyCode) == "" {
		return fmt.Errorf("loan template is missing transactionProcessingStrategyCode")
	}

	values := map[string]int{
		"loanTermFrequency": terms.TermFrequency,
		"repaymentEvery":    terms.RepaymentEvery,
	}
	for field, option := range map[string]loanOption{
		"loanTermFrequencyType":         terms.TermPeriodFrequencyType,
		"repaymentFrequencyType":        terms.RepaymentFrequencyType,
		"interestType":                  terms.InterestType,
		"interestCalculationPeriodType": terms.InterestCalculationPeriodType,
		"amortizationType":              terms.AmortizationType,
	} {
		if option.ID == nil || *option.ID < 0 {
			return fmt.Errorf("loan template has no valid %s option", field)
		}
		values[field] = *option.ID
	}
	for field, value := range values {
		if requested, supplied := body[field]; supplied && requested != float64(value) {
			return fmt.Errorf("%s does not match the selected loan product", field)
		}
		body[field] = value
	}
	body["numberOfRepayments"] = terms.NumberOfRepayments
	body["interestRatePerPeriod"] = terms.InterestRatePerPeriod
	body["transactionProcessingStrategyCode"] = terms.TransactionProcessingStrategyCode
	return nil
}
