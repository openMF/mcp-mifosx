// Copyright since 2026 Mifos Initiative
// This Source Code Form is subject to the terms of the Mozilla Public
// License, v. 2.0. If a copy of the MPL was not distributed with this
// file, You can obtain one at http://mozilla.org/MPL/2.0/.
package tools

import (
	"context"
	"encoding/json"
	"fmt"
	"strconv"

	"github.com/mark3labs/mcp-go/mcp"
)

// fineractLoan holds the fields of a GET /loans page item that decide and
// describe arrears.
type fineractLoan struct {
	ID          int64  `json:"id"`
	AccountNo   string `json:"accountNo"`
	ProductName string `json:"loanProductName"`
	InArrears   bool   `json:"inArrears"`
	Status      struct {
		Value string `json:"value"`
	} `json:"status"`
	Summary *struct {
		TotalOverdue         float64 `json:"totalOverdue"`
		PrincipalOutstanding float64 `json:"principalOutstanding"`
		Currency             struct {
			Code string `json:"code"`
		} `json:"currency"`
	} `json:"summary"`
}

// overdueLoan is one loan in the get_overdue_loans result.
type overdueLoan struct {
	LoanID               int64   `json:"loanId"`
	AccountNo            string  `json:"accountNo"`
	ProductName          string  `json:"productName"`
	Status               string  `json:"status"`
	TotalOverdue         float64 `json:"totalOverdue"`
	PrincipalOutstanding float64 `json:"principalOutstanding"`
	Currency             string  `json:"currency"`
}

// RegisterNativeLoanTools registers loan tools that need to work on Fineract's
// response rather than pass it through.
func (r *Registry) RegisterNativeLoanTools() {
	r.registerTools([]BaseToolDef{
		{
			Name: "get_overdue_loans",
			Description: "List a client's loans that are in arrears, that is loans Fineract marks inArrears or " +
				"reports an overdue amount above zero. Loans with nothing overdue are left out.",
			Method: "GET",
			Params: []ToolParam{
				{Name: "clientId", Type: "number", Required: true, Description: "The client's ID"},
			},
			Handler: r.getOverdueLoans,
		},
	})
}

// getOverdueLoans keeps only the client's overdue loans. Fineract's GET /loans
// has no arrears filter (it accepts clientId, status, accountNo, externalId and
// paging), so the list it returns holds every loan the client has, including
// pending, repaid and closed ones, and the filtering has to happen here. The
// Python server's get_overdue_loans applies the same rule.
func (r *Registry) getOverdueLoans(ctx context.Context, req mcp.CallToolRequest) (*mcp.CallToolResult, error) {
	args, ok := req.Params.Arguments.(map[string]interface{})
	if !ok {
		return mcp.NewToolResultError("Arguments must be a JSON object"), nil
	}
	clientID, ok := positiveID(args["clientId"])
	if !ok {
		return mcp.NewToolResultError("clientId must be a positive integer"), nil
	}

	data, err := r.Fineract.DoRequest("GET", "loans", nil, map[string]string{"clientId": clientID})
	if err != nil {
		return mcp.NewToolResultError(fmt.Sprintf("%v\nDetails: %s", err, string(data))), nil
	}
	var page struct {
		PageItems []fineractLoan `json:"pageItems"`
	}
	if err := json.Unmarshal(data, &page); err != nil {
		return mcp.NewToolResultError(fmt.Sprintf("Fineract returned loans this tool cannot read: %v", err)), nil
	}

	overdue := []overdueLoan{}
	for _, loan := range page.PageItems {
		var totalOverdue, principal float64
		var currency string
		if loan.Summary != nil {
			totalOverdue = loan.Summary.TotalOverdue
			principal = loan.Summary.PrincipalOutstanding
			currency = loan.Summary.Currency.Code
		}
		if !loan.InArrears && totalOverdue <= 0 {
			continue
		}
		overdue = append(overdue, overdueLoan{
			LoanID:               loan.ID,
			AccountNo:            loan.AccountNo,
			ProductName:          loan.ProductName,
			Status:               loan.Status.Value,
			TotalOverdue:         totalOverdue,
			PrincipalOutstanding: principal,
			Currency:             currency,
		})
	}

	result, err := json.Marshal(map[string]any{"overdueLoans": overdue, "count": len(overdue)})
	if err != nil {
		return mcp.NewToolResultError(err.Error()), nil
	}
	return mcp.NewToolResultText(fmt.Sprintf("SUCCESS: Executed get_overdue_loans. Client ID: %s. Result: %s",
		clientID, result)), nil
}

// positiveID returns an ID argument as plain digits. JSON numbers arrive as
// float64, which fmt would print as 1e+06 from a million up.
func positiveID(value interface{}) (string, bool) {
	text := fmt.Sprint(value)
	if number, ok := value.(float64); ok {
		text = strconv.FormatFloat(number, 'f', -1, 64)
	}
	id, err := strconv.ParseInt(text, 10, 64)
	if err != nil || id <= 0 {
		return "", false
	}
	return strconv.FormatInt(id, 10), true
}
