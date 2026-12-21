/**
 * Licensed to the Apache Software Foundation (ASF) under one
 * or more contributor license agreements. See the NOTICE file
 * distributed with this work for additional information
 * regarding copyright ownership. The ASF licenses this file
 * to you under the Apache License, Version 2.0 (the
 * "License"); you may not use this file except in compliance
 * with the License. You may obtain a copy of the License at
 *
 * http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing,
 * software distributed under the License is distributed on an
 * "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY
 * KIND, either express or implied. See the License for the
 * specific language governing permissions and limitations
 * under the License.
 */
package org.mifos.community.ai.mcp;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.ObjectWriter;

import org.eclipse.microprofile.rest.client.inject.RestClient;

import io.quarkiverse.mcp.server.Tool;
import io.quarkiverse.mcp.server.ToolArg;

import java.io.IOException;
import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.List;
import java.util.Optional;
import java.util.Set;
import org.jboss.logging.Logger;

import org.mifos.community.ai.mcp.client.MifosXClient;
import org.mifos.community.ai.mcp.dto.*;
import jakarta.inject.Inject;
import jakarta.validation.Validator;
import jakarta.validation.ConstraintViolation;
import jakarta.validation.ConstraintViolationException;

public class MifosXServer {

    @RestClient
    MifosXClient mifosXClient;
    
    @Inject
    Validator validator;
    @Inject
    ObjectMapper mapper;

    private static final Logger log = Logger.getLogger(MifosXServer.class);

    @Tool(description = "Search for a client account by account number or client full name")
    JsonNode getClientByAccount(@ToolArg(description = "Client account number (e.g. 00000001)") String clientAccountNumber) {
        SearchParameters searchParameters = new SearchParameters();
        searchParameters.query=clientAccountNumber;
        return mifosXClient.getClientByAccount(searchParameters);
    }
    
    @Tool(description = "Get client by id")
    JsonNode getClientDetailsById(@ToolArg(description = "Client Id (e.g. 1)") Integer clientId) {        
        return mifosXClient.getClientDetailsById(clientId);
    }

    @Tool(description = "Search for clients by name, account number, external ID, or other attributes. " +
            "Returns a paginated list of matching clients with id, displayName, accountNumber, " +
            "office, mobile number, status, and activation date. " +
            "Use this when you need to find a client before performing other operations.")
    JsonNode searchClient(
            @ToolArg(description = "Search text to match against client name, account number, external ID, etc. (e.g. VILMA)", required = true) String text,
            @ToolArg(description = "Page number (0-based). Defaults to 0.", required = false) Integer page,
            @ToolArg(description = "Page size. Defaults to 50.", required = false) Integer size) throws JsonProcessingException {

        Request request = new Request();
        request.setText(text != null ? text : "");

        ClientSearch clientSearch = new ClientSearch();
        clientSearch.setRequest(request);
        clientSearch.setPage(page != null ? page : 0);
        clientSearch.setSize(size != null ? size : 50);

        ObjectWriter ow = new ObjectMapper().writer().withDefaultPrettyPrinter();
        String jsonClientSearch = ow.writeValueAsString(clientSearch);
        return mifosXClient.searchClient(jsonClientSearch);
    }

    @Tool(description = "List clients with optional search text. Prefer searchClient for name-based lookups.")
    JsonNode listClients(@ToolArg(description = "Optional search text (e.g. John)", required = false) String searchText) throws JsonProcessingException {
        return searchClient(searchText != null ? searchText : "", 0, 50);
    }

    @Tool(description = "List accounts for a client by client ID")
    JsonNode listClientAccounts(@ToolArg(description = "Client ID as an integer number (e.g. 1)") Integer clientId
    ) throws JsonProcessingException{
        return mifosXClient.listClientAccounts(clientId);
    }

    @Tool(description = "Create a client using first name, last name, email address, mobile number and external id")
    JsonNode createClient(@ToolArg(description = "First Name (e.g. Jhon)", required = true) String firstName, 
            @ToolArg(description = "Last Name (e.g. Doe)", required = true) String lastName,
            @ToolArg(description = "Optional Email Address (e.g. jhon@gmail.com)", required = false) String emailAddress,
            @ToolArg(description = "Optional Mobile Number (e.g. +5215522649494)", required = false) String mobileNo,
            @ToolArg(description = "Optional External Id (e.g. VR12)", required = false) String externalId) throws JsonProcessingException {
        Client client = new Client();
        client.setFirstname(firstName);
        client.setLastname(lastName);
        if(emailAddress != null){
            client.setEmailAddress(emailAddress);
        }
        if(mobileNo != null){
            client.setMobileNo(mobileNo);
        }
        if(externalId != null){
            client.setExternalId(externalId);
        }                
        client.setOfficeId(1);
        client.setLegalFormId(1);
        client.setIsStaff("false");
        client.setActive(false);        
        client.setDateFormat("yyyy-MM-dd");
        client.setLocale("en");
        LocalDate currentDate = LocalDate.now();
        DateTimeFormatter dtf = DateTimeFormatter.ofPattern(client.getDateFormat());
        String formattedDate = currentDate.format(dtf);
        client.setActivationDate(formattedDate);
        client.setSubmittedOnDate(formattedDate);
        ArrayList<FamilyMember> familyMembers = new ArrayList<FamilyMember>();
        client.setFamilyMembers(familyMembers);
        ObjectWriter ow = new ObjectMapper().writer().withDefaultPrettyPrinter();
        String jsonClient = ow.writeValueAsString(client);
        return mifosXClient.createClient(jsonClient);
    }

    @Tool(description = "Activate a client. " +
            "You must provide the client ID. " +
            "If the client ID is not available but the client account is provided, " +
            "first call the Tool getClientByAccount with the client account to retrieve the client ID. " +
            "Then use that client ID to active the client. " +
            "Optionally provide an activation date. If omitted, today's date will be used.")
    JsonNode activateClient(@ToolArg(description = "Client Id (e.g. 1)") Integer clientId,
                            @ToolArg(description = "Activation Date (e.g. 22 April 2025)", required = false) String activationDate)
            throws JsonProcessingException {
        ClientActivation clientActivation = new ClientActivation();

        if (activationDate != null)
        {
            clientActivation.setActivationDate(activationDate);
        }
        else {
            LocalDate currentDate = LocalDate.now();
            DateTimeFormatter dtf = DateTimeFormatter.ofPattern("dd MMMM yyyy");
            String formattedDate = currentDate.format(dtf);
            clientActivation.setActivationDate(formattedDate);
        }
        clientActivation.setDateFormat("dd MMMM yyyy");
        clientActivation.setLocale("en");

        ObjectMapper ow = new ObjectMapper();
        String jsonActiveClient = ow.writeValueAsString(clientActivation);
        return mifosXClient.activateClient(clientId, "activate",jsonActiveClient);
    }

    @Tool(description = "Add an address to a client. " +
            "You must provide the client ID where the address will be added. " +
            "If the client ID is not available but the client account is provided, " +
            "first call the Tool getClientByAccount with the client account to retrieve the client ID. " +
            "Then use that client ID to add the family member. " +
            "Required fields: address type, address, neighborhood, number, " +
            "city, country, postal code, state province")
    JsonNode addAddress(@ToolArg(description = "Client Id (e.g. 1)") Integer clientId,
                        @ToolArg(description = "Address Type (e.g Home)") String addressType,
                        @ToolArg(description = "Address Line 1 (e.g. 742 Evergreen Terrace)") String adrress,
                        @ToolArg(description = "Address Line 2 (optional, e.g. Apt 2B)", required = false) String neighborhood,
                        @ToolArg(description = "Address Line 3 (optional, e.g. Floor 3)", required = false) String number,
                        @ToolArg(description = "City (e.g. Springfield)") String city,
                        @ToolArg(description = "State/Province (e.g. México)", required = false) String stateProvince,
                        @ToolArg(description = "Country (e.g. USA)", required = false) String country,
                        @ToolArg(description = "Postal Code (e.g. 12345)") String postalCode) throws JsonProcessingException {
        Address address = new Address();

        address.setAddressType(getCodeValueId(address.getAddressTypeCodeValueId(), addressType));
        address.setAddressLine1(adrress);
        address.setAddressLine2(Optional.ofNullable(neighborhood).orElse(""));
        address.setAddressLine3(Optional.ofNullable(number).orElse(""));
        address.setCity(city);
        address.setStateProvinceId(getCodeValueId(address.getStateProvinceCodeValueId(), stateProvince));
        address.setCountryId(getCodeValueId(address.getCountryCodeValueId(), country));
        address.setPostalCode(postalCode);

        ObjectMapper ow = new ObjectMapper();
        //ow.setSerializationInclusion(JsonInclude.Include.NON_NULL);

        Set<ConstraintViolation<Address>> violations = validator.validate(address);
        if (!violations.isEmpty()) {
            throw new ConstraintViolationException(violations);
        }

        String jsonAddress = ow.writeValueAsString(address);
        jsonAddress = jsonAddress.replace(":null", ":\"\"");
        log.info("jsonAddress: " + jsonAddress);
        return mifosXClient.addAddress(clientId,address.getAddressType(),jsonAddress);
    }

    @Tool(description = "Add a family member (personal reference) to a client. " +
            "You must provide the client ID where the family member will be added. " +
            "If the client ID is not available but the client account is provided, " +
            "first call the Tool getClientByAccount with the client account to retrieve the client ID. " +
            "Then use that client ID to add the family member. " +
            "Required fields: first name, last name, age, relationship, gender, date of birth, " +
            "optional fields: middle name, qualification, dependent status, profession, marital status, date format, locale.")
    JsonNode addFamilyMember(@ToolArg(description = "Client Id as an integer number (e.g. 1)") Integer clientId,
            @ToolArg(description = "First Name (e.g. Jhon)") String firstName,
            @ToolArg(description = "Middle Name (e.g. Cena), replace with \"\" if not provided", required = false) String middleName,
            @ToolArg(description = "Last Name (e.g. Doe)") String lastName,
            @ToolArg(description = "Qualification (e.g. MBA), replace with \"\" if not provided", required = false) String qualification,
            @ToolArg(description = "Age (e.g. 25)") Integer age,
            @ToolArg(description = "Is Dependent (e.g. Dependent), replace with \"\" if not provided", required = false) String isDependent,
            @ToolArg(description = "Relationship (e.g. friend)") String relationship,
            @ToolArg(description = "Gender (e.g. male)") String gender,
            @ToolArg(description = "Profession (e.g. unemployed), replace with \"\" if not provided", required = false) String profession,
            @ToolArg(description = "Marital Status (e.g. married)", required = false) String maritalStatus,
            @ToolArg(description = "Date of Birth (e.g. 03 June 2003)") String dateOfBirth,
            @ToolArg(description = "Date Format (e.g. dd MMMM yyyy)",required = false) String dateFormat,
            @ToolArg(description = "Locale (e.g. en)",required = false) String locale) throws JsonProcessingException {
        FamilyMember familyMember = new FamilyMember();

        familyMember.setIsDependent(isDependent.equalsIgnoreCase("dependent") ||
                isDependent.equalsIgnoreCase("is dependent") ? "true" : "false");

        familyMember.setRelationshipId(Optional.ofNullable(getCodeValueId(familyMember
                .getRelationshipCodeValueId(), relationship)).orElse(familyMember.getDefaultRelationshipId()));
        familyMember.setGenderId(Optional.ofNullable(getCodeValueId(familyMember
                .getGenderCodeValueId(), gender)).orElse(familyMember.getDefaultGenderId()));

        familyMember.setProfessionId(getCodeValueId(familyMember.getProfessionCodeValueId(), profession));
        familyMember.setMaritalStatusId(getCodeValueId(familyMember.getMaritalStatusCodeValueId(), maritalStatus));

        familyMember.setFirstName(firstName);
        familyMember.setMiddleName(Optional.ofNullable(middleName).orElse(""));
        familyMember.setLastName(lastName);
        familyMember.setQualification(Optional.ofNullable(qualification).orElse(""));
        familyMember.setAge(age);
        familyMember.setDateOfBirth(dateOfBirth);
        familyMember.setDateFormat("dd MMMM yyyy");

        familyMember.setLocale("en");

        ObjectMapper ow = new ObjectMapper();
        //ow.setSerializationInclusion(JsonInclude.Include.NON_NULL);
        String jsonClient = ow.writeValueAsString(familyMember);
        jsonClient = jsonClient.replace(":null", ":\"\"");

        return mifosXClient.addFamilyMember(clientId, jsonClient);
    }

    @Tool(description = "Create a savings product. " +
            "Provide only the following inputs: name, short name, description, and currency. " +
            "All other values will be automatically set with default configuration. " +
            "Use this to quickly initialize standard savings products.")
    JsonNode createSavingProduct(@ToolArg(description = "Saving product name (e.g. WALLET)") String name,
        @ToolArg(description = "Short name of the savings product (e.g. WL01)") String shortName,
        @ToolArg(description = "Short description of the savings product (e.g. WALLET PRODUCT)") String description,
        @ToolArg(description = "Currency for the savings product (e.g. USD)") String currency) throws JsonProcessingException{
        SavingProduct savingProduct = new SavingProduct();

        savingProduct.setName(name);
        savingProduct.setShortName(shortName);
        savingProduct.setDescription(description);
        savingProduct.setCurrencyCode(getCurrencyCode(currency));
        savingProduct.setDigitsAfterDecimal(2);
        savingProduct.setInMultiplesOf(null);
        savingProduct.setNominalAnnualInterestRate(0);
        savingProduct.setInterestCompoundingPeriodType(1);
        savingProduct.setInterestPostingPeriodType(4);
        savingProduct.setInterestCalculationType(1);
        savingProduct.setInterestCalculationDaysInYearType(365);
        savingProduct.setWithdrawalFeeForTransfers("false");
        savingProduct.setEnforceMinRequiredBalance("false");
        savingProduct.setAllowOverdraft("false");
        savingProduct.setWithHoldTax("false");
        savingProduct.setIsDormancyTrackingActive("false");

        ArrayList<Charge> charges = new ArrayList<>();
        savingProduct.setCharges(charges);

        savingProduct.setAccountingRule(1);
        savingProduct.setLocale("en");

        ObjectMapper ow = new ObjectMapper();

        Set<ConstraintViolation<SavingProduct>> violations = validator.validate(savingProduct);
        if (!violations.isEmpty()) {
            throw new ConstraintViolationException(violations);
        }

        String jsonClient = ow.writeValueAsString(savingProduct);
        jsonClient = jsonClient.replace(":null", ":\"\"");

        return mifosXClient.createSavingsProduct(jsonClient);
    }

    @Tool(description = "List out savings products")
    JsonNode getSavingsProducts()
            throws JsonProcessingException{
        return mifosXClient.getSavingsProducts();
    }

    @Tool(description = "Create a new savings account application. " +
            "You must provide the savings product ID and the client ID. " +
            "If the product ID is not available but the product name or short name is provided, " +
            "first call the Tool getSavingsProducts with the name or short name, and use the ID of the product that matches. " +
            "If the client ID is not available but the client account is provided, " +
            "first call the Tool getClientByAccount with the client account to retrieve the client ID. " +
            "You can also provide an external ID as an optional field.")
    JsonNode newSavingsAccountApplication(@ToolArg(description = "Client Id as an integer number (e.g. 1)") Integer clientId,
                                          @ToolArg(description = "Saving product ID as an integer number (e.g. 1)") Integer productId,
                                          @ToolArg(description = "External Id (e.g CR03)", required = false) String externalId)
            throws IOException, JsonProcessingException {
        SavingProductApplication savingProductApplication = new SavingProductApplication();
        ObjectMapper ow = new ObjectMapper();
        LocalDate currentDate = LocalDate.now();
        DateTimeFormatter dtf = DateTimeFormatter.ofPattern("dd MMMM yyyy");
        String formattedDate = currentDate.format(dtf);

        JsonNode templateSavingApplication = mifosXClient.getTemplateSavingsAccount(clientId, productId);

        savingProductApplication.setProductId(productId);
        savingProductApplication.setSubmittedOnDate(formattedDate);
        savingProductApplication.setFieldOfficerId(null);
        savingProductApplication.setExternalId("");
        savingProductApplication.setNominalAnnualInterestRate(templateSavingApplication.get("nominalAnnualInterestRate").asInt());
        savingProductApplication.setInterestCompoundingPeriodType(templateSavingApplication.get("interestCompoundingPeriodType").get("id").asInt());
        savingProductApplication.setInterestPostingPeriodType(templateSavingApplication.get("interestPostingPeriodType").get("id").asInt());
        savingProductApplication.setInterestCalculationType(templateSavingApplication.get("interestCalculationType").get("id").asInt());
        savingProductApplication.setInterestCalculationDaysInYearType(templateSavingApplication.get("interestCalculationDaysInYearType").get("id").asInt());
        savingProductApplication.setWithdrawalFeeForTransfers(templateSavingApplication.get("withdrawalFeeForTransfers").asText());
        savingProductApplication.setLockinPeriodFrequency(null);
        savingProductApplication.setLockinPeriodFrequencyType(null);
        savingProductApplication.setAllowOverdraft(templateSavingApplication.get("allowOverdraft").asText());
        savingProductApplication.setEnforceMinRequiredBalance(templateSavingApplication.get("enforceMinRequiredBalance").asText());

        JsonNode chargesNode = templateSavingApplication.get("charges");
        ArrayList<Charge> charges = ow.readerForListOf(Charge.class).readValue(chargesNode);

        savingProductApplication.setCharges(charges);
        savingProductApplication.setDateFormat("dd MMMM yyyy");
        savingProductApplication.setMonthDayFormat("dd MMMM");
        savingProductApplication.setLocale("en");
        savingProductApplication.setClientId(clientId);

        String jsonSavingProductApplication = ow.writeValueAsString(savingProductApplication);
        jsonSavingProductApplication = jsonSavingProductApplication.replace(":null", ":\"\"");

        return mifosXClient.newSavingAccountApplication(jsonSavingProductApplication);
    }

    @Tool(description = "Retrieve a savings account by its external ID. " +
            "If the user does not specify which data to return, only show: accountNo, clientName, currencyCode, and accountBalance.")
    JsonNode getSavingsAccountByExternalId(@ToolArg (description = "External Id of the savings account (e.g EXTH01)") String externalId)
        throws IOException, JsonProcessingException {

        return mifosXClient.getSavingsAccountByExternalId(externalId);
    }

    @Tool(description = "Approve a savings account. " +
            "You must provide the account ID. " +
            "If the account ID is not available but the external ID is provided, " +
            "first call the Tool getSavingsAccountByExternalId with the external ID to retrieve the account ID. " +
            "Then use that account ID to approve the savings account. " +
            "You can optionally include a note for approval consideration.")
    JsonNode approveSavingsAccount(@ToolArg(description = "Source the account ID of the savings account as an integer number (e.g. 1)") Integer accountId,
                                   @ToolArg(description = "Note for approval consideration (e.g. Some observation)", required = false) String note)
            throws JsonProcessingException {
        SavingAccountApproval savingAccountApproval = new SavingAccountApproval();
        String command = "approve";
        ObjectMapper ow = new ObjectMapper();
        LocalDate currentDate = LocalDate.now();
        DateTimeFormatter dtf = DateTimeFormatter.ofPattern("dd MMMM yyyy");
        String formattedDate = currentDate.format(dtf);

        savingAccountApproval.setApprovedOnDate(formattedDate);
        savingAccountApproval.setDateFormat("dd MMMM yyyy");
        savingAccountApproval.setLocale("en");
        savingAccountApproval.setNote(note);

        String jsonSavingsAccountActivation = ow.writeValueAsString(savingAccountApproval);
        return mifosXClient.approveSavingsAccount(accountId,command,jsonSavingsAccountActivation);
    }

    @Tool(description = "Activate a savings account. " +
            "You must provide the account ID. " +
            "If the account ID is not available but the external ID is provided, " +
            "first call the Tool getSavingsAccountByExternalId with the external ID to retrieve the account ID. " +
            "Then use that account ID to approve the savings account. ")
    JsonNode activateSavingsAccount(@ToolArg(description = "Source the account ID of the savings account as an integer number  (e.g. 1)") Integer accountId)
            throws JsonProcessingException {
        SavingAccountActivation savingAccountActivation = new SavingAccountActivation();
        String command = "activate";
        ObjectMapper ow = new ObjectMapper();
        LocalDate currentDate = LocalDate.now();
        DateTimeFormatter dtf = DateTimeFormatter.ofPattern("dd MMMM yyyy");
        String formattedDate = currentDate.format(dtf);

        savingAccountActivation.setActivatedOnDate(formattedDate);
        savingAccountActivation.setDateFormat("dd MMMM yyyy");
        savingAccountActivation.setLocale("en");

        String jsonSavingsAccountActivation = ow.writeValueAsString(savingAccountActivation);
        return mifosXClient.activateSavingsAccount(accountId,command,jsonSavingsAccountActivation);
    }

    @Tool(description = "Create a savings transaction (deposit or withdrawal) for a specific account. " +
            "Provide: account ID, transaction (deposit or withdrawal), payment type, " +
            "transaction amount, and optionally a note and transaction date. " +
            "If no date is provided, the current date will be used. " +
            "If the account ID is not available but the external ID is provided, " +
            "first call the Tool getSavingsAccountByExternalId with the external ID to retrieve the account ID. " )
    JsonNode newSavingsTransaction(
            @ToolArg(description = "Account ID for whom the transaction is being made as an integer number (e.g. 1).") Integer accountId,
            @ToolArg(description = "Type of transaction: either DEPOSIT or WITHDRAWAL. (e.g. deposit)") String transaction,
            @ToolArg(description = "Optional note or description for the transaction (e.g. NOTE).", required = false) String note,
            @ToolArg(description = "Payment method used (e.g. Money Transfer).") String paymentType,
            @ToolArg(description = "Amount of money involved in the transaction (e.g. 1000).") double transactionAmount,
            @ToolArg(description = "Optional transaction date in 'dd MMMM yyyy' format (e.g. 09 May 2025). " +
                    "If not provided, current date is used.", required = false) String transactionDate)
            throws JsonProcessingException{
        JsonNode jsonTemplate = mifosXClient.getSavingsTransactionTemplate(accountId);
        ObjectMapper ow = new ObjectMapper();
        SavingsTransactionTemplate template = ow.treeToValue(jsonTemplate, SavingsTransactionTemplate.class);

        SavingsTransaction savingsTransaction = new SavingsTransaction();


        try {
            PaymentType matchingPaymentType = template.getPaymentTypeOptions().stream()
                    .filter(pt -> pt.getName().equalsIgnoreCase(paymentType))
                    .findFirst()
                    .orElse(null);

            if (matchingPaymentType != null) {
                savingsTransaction.setPaymentTypeId(matchingPaymentType.getId());
            }
        } catch (NullPointerException e) {
            log.error("The provided payment type does not match any of the available options", e);
        }

        savingsTransaction.setDateFormat("dd MMMM yyyy");
        savingsTransaction.setLocale("en");
        savingsTransaction.setNote(Optional.ofNullable(note).orElse(""));

        savingsTransaction.setTransactionAmount(transactionAmount);
        savingsTransaction.setTransactionDate(Optional.ofNullable(transactionDate).orElse(template.getDate()));

        String jsonSavingsTransaction = ow.writeValueAsString(savingsTransaction);
        jsonSavingsTransaction = jsonSavingsTransaction.replace(":null", ":\"\"");

        return mifosXClient.newSavingsTransaction(accountId, transaction.toLowerCase(), jsonSavingsTransaction);
    }

    @Tool(description = "Execute fund transfers from a savings account to another savings account or to a loan account. " +
            "To execute the fund transfer, it is necessary to provide the source account details: " +
            "office, client, account type (use 1 for loan accounts and 2 for savings accounts), " +
            "account number, and transaction amount. " +
            "To define the destination account, specify the office, client, " +
            "account type (use 1 for loan accounts and 2 for savings accounts), and destination account number. " +
            "To get all clients details, use the \"listClients\" Tool by searching with the client name. " +
            "To get all accounts details, use the \"listClientAccounts\" Tool with the client ID as a query parameter. " +
            "If the results from these tools do not match the provided information, do not execute this Tool. ")
    JsonNode transferFunds (
        @ToolArg(description = "Source office ID as an integer number (e.g. 1)") Integer fromOffice,
        @ToolArg(description = "Source client ID as an integer number (e.g. 1)") Integer fromClient,
        @ToolArg(description = "Source account type: \"1\" for savings, \"2\" for loans as a string (e.g. \"2\")") String fromAccountType,
        @ToolArg(description = "Source account ID as a string (e.g. \"1\")") String fromAccountId,

        @ToolArg(description = "Destination office ID as a integer number (e.g. 1)") Integer toOffice,
        @ToolArg(description = "Destination client ID as a integer number (e.g. 1)") Integer toClient,
        @ToolArg(description = "Destination account type: 1 for savings, 2 for loans as a integer number (e.g. 2)") Integer toAccountType,
        @ToolArg(description = "Destination account ID as a integer number (e.g. 1)") Integer toAccountId,

        @ToolArg(description = "Transfer amount as a decimal number (e.g. 984.76)") Double transferAmount,
        @ToolArg(description = "Optional note describing the transfer as a string (e.g. \"Credit payment\"))", required = false) String transferDescription
    ) throws JsonProcessingException {
        TransferFunds tf = new TransferFunds();
        ObjectMapper ow = new ObjectMapper();

        LocalDate currentDate = LocalDate.now();
        DateTimeFormatter dtf = DateTimeFormatter.ofPattern("dd MMMM yyyy");
        String formattedDate = currentDate.format(dtf);

        tf.setFromOfficeId(fromOffice);
        tf.setFromClientId(fromClient);
        tf.setFromAccountType(fromAccountType);
        tf.setFromAccountId(fromAccountId);
        tf.setToOfficeId(toOffice);
        tf.setToClientId(toClient);
        tf.setToAccountType(toAccountType);
        tf.setToAccountId(toAccountId);
        tf.setTransferDate(formattedDate);
        tf.setTransferAmount(transferAmount);
        tf.setTransferDescription(Optional.ofNullable(transferDescription).orElse(""));

        String jsonTransferFunds = ow.writeValueAsString(tf);
        return mifosXClient.transferFunds(jsonTransferFunds);
    }

    @Tool(description = "Create a loan product. " +
            "Provide only the following inputs: name, short name, principal, number of repayments, nominal interest rate, " +
            "repayment frequency, repayment frequency type (valid values: DAYS, WEEKS, MONTHS...), and currency. " +
            "All other values will be automatically set with default configuration. " +
            "Use this to quickly initialize standard loan products.")
    JsonNode createLoanProduct (@ToolArg(description = "Name of the loan product (e.g. BRONZE).") String name,
                                       @ToolArg(description = "Short code of the loan product (e.g. LB01).") String shortName,
                                       @ToolArg(description = "Principal amount (e.g. 10000).") Double principal,
                                       @ToolArg(description = "Number of Repayments (e.g. 12).") Integer numberOfRepayments,
                                       @ToolArg(description = "Nominal Interest Rate per period  (e.g. 1.0).") Double nominalInterestRate,
                                       @ToolArg(description = "Repayment Frequency is the interval between repayments (e.g. 1).") Integer repaymentFrequency,
                                       @ToolArg(description = "Repayment Frequency Type is the unit of time for repayment (e.g. MONTHS).") String repaymentFrequencyType,
                                       @ToolArg(description = "ISO Currency Code to use, either code or name (e.g. USD or US Dollar).") String currency)
        throws JsonProcessingException, IOException {
        ObjectMapper ow = new ObjectMapper();

        LoanProduct loanProduct = new LoanProduct();
        AllowAttributeOverrides allowAttributeOverrides = new AllowAttributeOverrides();

        List<Types> interestRateVariationsForBorrowerCycle = new ArrayList<>();
        List<Types> numberOfRepaymentVariationsForBorrowerCycle = new ArrayList<>();
        List<Types> principalVariationsForBorrowerCycle = new ArrayList<>();


        JsonNode repaymentOptionsNode = mifosXClient.getLoanProductTemplate().get("repaymentFrequencyTypeOptions");
        List<Types> repaymentOptions = ow.readerForListOf(Types.class).readValue(repaymentOptionsNode);


        loanProduct.setName(name);
        loanProduct.setShortName(shortName);
        loanProduct.setPrincipal(principal);
        loanProduct.setNumberOfRepayments(numberOfRepayments);
        loanProduct.setInterestRatePerPeriod(nominalInterestRate);
        loanProduct.setRepaymentEvery(repaymentFrequency);

        for (Types repaymentOption : repaymentOptions) {
            if (repaymentOption.getValue().equalsIgnoreCase(repaymentFrequencyType)) {
                loanProduct.setRepaymentFrequencyType(repaymentOption.getId());
            }
        }

        loanProduct.setCurrencyCode(getCurrencyCode(currency));

        loanProduct.setAllowAttributeOverrides(allowAttributeOverrides);

        loanProduct.setInterestRateVariationsForBorrowerCycle(interestRateVariationsForBorrowerCycle);
        loanProduct.setNumberOfRepaymentVariationsForBorrowerCycle(numberOfRepaymentVariationsForBorrowerCycle);
        loanProduct.setPrincipalVariationsForBorrowerCycle(principalVariationsForBorrowerCycle);

        ArrayList<Charge> charges = new ArrayList<>();
        loanProduct.setCharges(charges);


        ObjectWriter owf = new ObjectMapper().writer().withDefaultPrettyPrinter();
        String jsonDefaultLoanProduct = ow.writeValueAsString(loanProduct);

        log.info("\n\n ******** Contenido de loanProduct enviado al backend ********\n" + jsonDefaultLoanProduct + "\n\n");

        return mifosXClient.createLoanProduct(jsonDefaultLoanProduct);
    }

    @Tool(description = "Create an application for a new loan account using a product ID and a client's account number. " +
            "The following fields are required: clientId, loanType, and productId. " +
            "Optional fields include numberOfRepayments, loanType, principal, productId, repaymentEvery, and expectedDisbursementDate.")
    JsonNode newLoanAccountApplication(@ToolArg(description = "Client Id (e.g. 1)") Integer clientId,
                                       @ToolArg(description = "Loan Type (e.g. Individual)") String loanType,
                                       @ToolArg(description = "Product Id (e.g 2)") Integer productId,
                                       @ToolArg(description = "Expected Disbursement Date (e.g 14 April 2025)", required = false) String expectedDisbursementDate,
                                       //@ToolArg(description = "Interest Rate Frequency Type (e.g 2)") String interestRateFrequencyType,
                                       //@ToolArg(description = "Interest Rate Per Period (e.g 5)") Double interestRatePerPeriod,
                                       //@ToolArg(description = "Is Equal Amortization (e.g \"false\")") String isEqualAmortization,
                                       @ToolArg(description = "Number Of Repayments (e.g 2)", required = false) Integer numberOfRepayments,
                                       @ToolArg(description = "Principal (e.g 1000)", required = false) Double principal,
                                       @ToolArg(description = "Repayment Every (e.g 2)", required = false) Integer repaymentEvery
                                       //@ToolArg(description = "Repayment Frequency Type (e.g 2)") String repaymentFrequencyType,
                                       /*@ToolArg(description = "Submitted on Date (e.g 14 April 2025)") String submittedOnDate*/)
            throws JsonProcessingException {
        LoanProductApplication loanProductApplication = new LoanProductApplication();
        ArrayList<Charge> charges = new ArrayList<>();
        ArrayList<AddLoanProductCollateralRequest> colateral = new ArrayList<>();


        JsonNode loanApplicationTemplateJson = mifosXClient.getLoanProductApplicationTemplate("true","true",productId,clientId,loanType.toLowerCase());
        log.info("\n\n ******** JSON LOAN APPLICATION TEMPLATE ********\n\n" + loanApplicationTemplateJson + "\n\n");
        LoanProductApplicationTemplate lpat = mapper.treeToValue(loanApplicationTemplateJson, LoanProductApplicationTemplate.class);
        log.info("\n\n ******** TEMPLATE HAS BEEN DESERIALIZED ********\n\n" );

        loanProductApplication.setAllowPartialPeriodInterestCalcualtion("false");
        loanProductApplication.setAmortizationType(lpat.getAmortizationType().getId());
        loanProductApplication.setCharges(charges);
        loanProductApplication.setClientId(clientId);
        loanProductApplication.setCollateral(colateral);
        loanProductApplication.setCreateStandingInstructionAtDisbursement("");
        loanProductApplication.setDateFormat("dd MMMM yyyy");
        loanProductApplication.setExpectedDisbursementDate(Optional.ofNullable(expectedDisbursementDate).orElse(lpat.getExpectedDisbursementDate()));
        loanProductApplication.setExternalId(Optional.ofNullable(lpat.getProduct().getExternalId()).orElse(""));
        loanProductApplication.setFundId(null); // It should be included in the template
        loanProductApplication.setInterestCalculationPeriodType(lpat.getInterestCalculationPeriodType().getId());
        loanProductApplication.setInterestChargedFromDate(null);
        loanProductApplication.setInterestRateFrequencyType(lpat.getInterestRateFrequencyType().getId());
        loanProductApplication.setInterestRatePerPeriod(lpat.getInterestRatePerPeriod());
        loanProductApplication.setInterestType(lpat.getInterestType().getId());
        loanProductApplication.setIsEqualAmortization(lpat.getIsEqualAmortization());
        loanProductApplication.setIsTopup(lpat.getIsTopup());
        loanProductApplication.setLinkAccountId(null); // It should be included in the template
        loanProductApplication.setLoanIdToClose(null); // It should be included in the template
        loanProductApplication.setLoanOfficerId(null); // It should be included in the template
        loanProductApplication.setLoanPurposeId(null); // It should be included in the template
        loanProductApplication.setLoanTermFrequency(lpat.getTermFrequency());
        loanProductApplication.setLoanTermFrequencyType(lpat.getTermPeriodFrequencyType().getId());
        loanProductApplication.setLoanType(loanType.toLowerCase());
        loanProductApplication.setLocale("en");
        loanProductApplication.setNumberOfRepayments(Optional.ofNullable(numberOfRepayments).orElse(lpat.getNumberOfRepayments()));
        loanProductApplication.setPrincipal(Optional.ofNullable(principal).orElse(lpat.getPrincipal()));
        loanProductApplication.setProductId(productId);
        loanProductApplication.setRepaymentEvery(Optional.ofNullable(repaymentEvery).orElse(lpat.getRepaymentEvery()));
        loanProductApplication.setRepaymentFrequencyDayOfWeekType(null);
        loanProductApplication.setRepaymentFrequencyNthDayType(null);
        loanProductApplication.setRepaymentFrequencyType(lpat.getRepaymentFrequencyType().getId());
        loanProductApplication.setRepaymentsStartingFromDate("");

        LocalDate currentDate = LocalDate.now();
        DateTimeFormatter dtf = DateTimeFormatter.ofPattern(loanProductApplication.getDateFormat());
        String formattedDate = currentDate.format(dtf);

        loanProductApplication.setSubmittedOnDate(formattedDate);
        loanProductApplication.setTransactionProcessingStrategyCode(lpat.getTransactionProcessingStrategyCode());

        ObjectMapper ow = new ObjectMapper();
        String jsonLoanAccountApplication = ow.writeValueAsString(loanProductApplication);
        jsonLoanAccountApplication = jsonLoanAccountApplication.replace(":null", ":\"\"");

        return mifosXClient.newLoanAccountApplication(jsonLoanAccountApplication);
    }

    @Tool(description = "Approve a loan account using the account number. " +
            "Optionally, include the approval date, expected disbursement date, approved loan amount, and a note.")
    JsonNode approveLoanAccount(
            @ToolArg(description = "Account number as a number (e.g. 2)") Integer accountNumber,
            @ToolArg(description = "Account approval date in 'dd MMMM yyyy' format (e.g. \"29 May 2025\"). Defaults to today.", required = false) String approvalDate,
            @ToolArg(description = "Expected disbursement date in 'dd MMMM yyyy' format (e.g. \"30 May 2025\"), on or after the approval date. Defaults to today.", required = false) String expectedDisbursementDate,
            @ToolArg(description = "Approved loan amount as a number (e.g. 10000.00)", required = false) Double approvedLoanAmount,
            @ToolArg(description = "Note for approval consideration (e.g. \"Urgent disbursement requested\")", required = false) String note
    ) throws JsonProcessingException {
        LoanAccountApproval loanAccountApproval = new LoanAccountApproval();
        JsonNode jsonNode = mifosXClient.getLoanApprovalTemplate(accountNumber,"approval");
        ObjectMapper ow = new ObjectMapper();
        LoanAccountApprovalTemplate loanAccountApprovalTemplate = ow.treeToValue(jsonNode, LoanAccountApprovalTemplate.class);
        String command = "approve";

        loanAccountApproval.setDateFormat("dd MMMM yyyy");

        LoanApprovalDates.Dates dates = LoanApprovalDates.resolve(
                approvalDate, expectedDisbursementDate, loanAccountApprovalTemplate.getApprovalDate());
        loanAccountApproval.setApprovedOnDate(dates.approvedOnDate());
        loanAccountApproval.setExpectedDisbursementDate(dates.expectedDisbursementDate());

        loanAccountApproval.setApprovedLoanAmount(Optional.ofNullable(approvedLoanAmount).orElse(loanAccountApprovalTemplate.getApprovalAmount()));
        loanAccountApproval.setNote(Optional.ofNullable(note).orElse(""));
        loanAccountApproval.setLocale("en");

        String jsonLoanAccountActivation = ow.writeValueAsString(loanAccountApproval);
        return mifosXClient.approveLoanAccount(accountNumber,command,jsonLoanAccountActivation);
    }

    @Tool(description = "Disburse a loan account using the account number and payment type. " +
            "Optionally, include the disbursement amount, external ID, note, and payment-related details.")
    JsonNode disburseLoanAccount(
            @ToolArg(description = "Account number as a number (e.g. 1)") Integer loanAccountNumber,
            @ToolArg(description = "Payment type name as a string (e.g. \"Money Transfer\")") String paymentType,
            @ToolArg(description = "Disbursement amount as a number (e.g. 10000.00). If omitted, the system uses the approved amount.", required = false) Double transactionAmount,
            @ToolArg(description = "External ID for the transaction as a string (e.g. \"LDT01\")", required = false) String externalId,
            @ToolArg(description = "Optional note related to the disbursement as a string (e.g. \"FYI\")", required = false) String note,
            @ToolArg(description = "Payment account number as a string (e.g. \"100\")", required = false) String paymentAccountNumber,
            @ToolArg(description = "Check number as a string, if payment was made by check (e.g. \"101\")", required = false) String paymentCheckNumber,
            @ToolArg(description = "Bank routing code as a string (e.g. \"102\")", required = false) String paymentRoutingCode,
            @ToolArg(description = "Receipt number as a string provided for the payment (e.g. \"103\")", required = false) String paymentReceiptNumber,
            @ToolArg(description = "Bank number related to the payment as a string (e.g. \"104\")", required = false) String paymentBankNumber
    ) throws JsonProcessingException {
        String command = "disburse";
        PaymentType selectedPaymentType = null;

        DisburseLoanAccount disburseLoanAccount = new DisburseLoanAccount();
        JsonNode jsonNode = mifosXClient.getDisburseLoanAccount(loanAccountNumber,command);
        ObjectMapper ow = new ObjectMapper();
        DisburseLoanAccountTemplate template = ow.treeToValue(jsonNode, DisburseLoanAccountTemplate.class);

        disburseLoanAccount.setActualDisbursementDate(template.getDate());
        disburseLoanAccount.setTransactionAmount(Optional.ofNullable(transactionAmount).orElse(template.getAmount()));
        disburseLoanAccount.setExternalId(Optional.ofNullable(externalId).orElse(""));

        for(PaymentType pt : template.getPaymentTypeOptions()) {
            if (pt.getName().equalsIgnoreCase(paymentType)) {
                selectedPaymentType = pt;
                break;
            }
        }
        if (selectedPaymentType == null) {
            throw new IllegalArgumentException("Invalid payment type: '" + paymentType + "'. Please provide a valid payment type.");
        }

        disburseLoanAccount.setPaymentTypeId(selectedPaymentType.getId());
        disburseLoanAccount.setNote(Optional.ofNullable(note).orElse(""));
        disburseLoanAccount.setAccountNumber(Optional.ofNullable(paymentAccountNumber).orElse(""));
        disburseLoanAccount.setCheckNumber(Optional.ofNullable(paymentCheckNumber).orElse(""));
        disburseLoanAccount.setRoutingCode(Optional.ofNullable(paymentRoutingCode).orElse(""));
        disburseLoanAccount.setReceiptNumber(Optional.ofNullable(paymentReceiptNumber).orElse(""));
        disburseLoanAccount.setBankNumber(Optional.ofNullable(paymentBankNumber).orElse(""));
        disburseLoanAccount.setLocale("en");

        String jsonDisburseLoanAccount = ow.writeValueAsString(disburseLoanAccount);
        return mifosXClient.disburseLoanAccount(loanAccountNumber,command,jsonDisburseLoanAccount);
    }

    private long resolveRepaymentLoanId(String accountNo) {
        if (accountNo == null || accountNo.isBlank()) {
            throw new IllegalArgumentException("Loan account number is required.");
        }

        JsonNode response = mifosXClient.findLoansByAccountNo(accountNo);
        JsonNode loans = response == null ? null : response.get("pageItems");
        if (loans == null || !loans.isArray()) {
            throw new IllegalStateException("Invalid loan lookup response from Fineract.");
        }
        JsonNode total = response.path("totalFilteredRecords");
        if (!total.isIntegralNumber() || !total.canConvertToLong()
                || total.longValue() < loans.size() || (loans.isEmpty() && total.longValue() != 0)) {
            throw new IllegalStateException("Invalid loan count in Fineract lookup response.");
        }
        if (loans.isEmpty()) {
            throw new IllegalArgumentException("No loan found for this account number.");
        }
        if (total.longValue() > 1) {
            throw new IllegalArgumentException("Multiple loans found for this account number.");
        }

        JsonNode loan = loans.get(0);
        String returnedAccountNo = loan.path("accountNo").textValue();
        if (returnedAccountNo == null || returnedAccountNo.isBlank()) {
            throw new IllegalStateException("Missing loan account number in Fineract lookup response.");
        }
        if (!accountNo.equals(returnedAccountNo)) {
            throw new IllegalArgumentException("The returned loan account number does not match.");
        }
        JsonNode id = loan.path("id");
        if (!id.isIntegralNumber() || !id.canConvertToLong() || id.longValue() <= 0) {
            throw new IllegalStateException("Fineract returned an invalid loan ID.");
        }
        return id.longValue();
    }

    @Tool(description = "Make a loan repayment using the loan account number and payment type. " +
            "Optionally, include the repayment amount, transaction date, external ID, a note, and payment details.")
    JsonNode makeLoanRepayment (@ToolArg(description = "Exact loan account number, including leading zeros (e.g. 000042)") String loanAccountNumber,
                                @ToolArg(description = "Name of the payment type as a string (e.g. \"Money Transfer\")") String paymentType,
                                @ToolArg(description = "Repayment amount as a number (e.g. 6687.59). " +
                                        "If omitted, the system uses the expected repayment amount.", required = false) Double amount,
                                @ToolArg(description = "Date of the repayment in format 'dd MMMM yyyy' as a string (e.g. \"10 June 2025\"). " +
                                        "If omitted, the system uses the current date.", required = false) String transactionDate,
                                @ToolArg(description = "External identifier for the transaction as a string (e.g. \"RPT01\")", required = false) String externalId,
                                @ToolArg(description = "Optional note related to the disbursement as a string (e.g. \"FYI\")", required = false) String note,
                                @ToolArg(description = "Payment account number as a string (e.g. \"100\")", required = false) String paymentAccountNumber,
                                @ToolArg(description = "Check number if payment was made by check as a string (e.g. \"101\")", required = false) String paymentCheckNumber,
                                @ToolArg(description = "Bank routing code as a string (e.g. \"102\")", required = false) String paymentRoutingCode,
                                @ToolArg(description = "Receipt number provided for the payment as a string (e.g. \"103\")", required = false) String paymentReceiptNumber,
                                @ToolArg(description = "Bank number related to the payment as a string (e.g. \"104\")", required = false) String paymentBankNumber)
            throws JsonProcessingException {
        String command = "repayment";
        LoanRepayment loanRepayment = new LoanRepayment();
        PaymentType selectedPaymentType = null;

        long loanId = resolveRepaymentLoanId(loanAccountNumber);
        JsonNode jsonNode = mifosXClient.getLoanRepaymentTemplate(loanId, command);
        ObjectMapper ow = new ObjectMapper();
        LoanRepaymentTemplate template = ow.treeToValue(jsonNode, LoanRepaymentTemplate.class);

        for(PaymentType pt : template.getPaymentTypeOptions()) {
            if (pt.getName().equalsIgnoreCase(paymentType)) {
                selectedPaymentType = pt;
                break;
            }
        }
        if (selectedPaymentType == null) {
            throw new IllegalArgumentException("Invalid payment type: '" + paymentType + "'. Please provide a valid payment type.");
        }

        loanRepayment.setTransactionDate(Optional.ofNullable(transactionDate).orElse(template.getDate()));
        loanRepayment.setTransactionAmount(Optional.ofNullable(amount).orElse(template.getAmount()));
        loanRepayment.setExternalId(Optional.ofNullable(externalId).orElse(""));
        loanRepayment.setPaymentTypeId(selectedPaymentType.getId());

        loanRepayment.setNote(Optional.ofNullable(note).orElse(""));
        loanRepayment.setAccountNumber(Optional.ofNullable(paymentAccountNumber).orElse(""));
        loanRepayment.setCheckNumber(Optional.ofNullable(paymentCheckNumber).orElse(""));
        loanRepayment.setRoutingCode(Optional.ofNullable(paymentRoutingCode).orElse(""));
        loanRepayment.setReceiptNumber(Optional.ofNullable(paymentReceiptNumber).orElse(""));
        loanRepayment.setBankNumber(Optional.ofNullable(paymentBankNumber).orElse(""));

        loanRepayment.setDateFormat("dd MMMM yyyy");
        loanRepayment.setLocale("en");

        String jsonLoanRepayment = ow.writeValueAsString(loanRepayment);
        return mifosXClient.loanRepayment(loanId, command, jsonLoanRepayment);
    }

    // --- Charges Domain ---

    @Tool(description = "List all available charges (fees and penalties) configured in the system")
    JsonNode listCharges() {
        return mifosXClient.getCharges();
    }

    @Tool(description = "Get details of a specific charge by its ID")
    JsonNode getChargeById(@ToolArg(description = "Charge ID as an integer (e.g. 1)") Integer chargeId) {
        return mifosXClient.getChargeById(chargeId);
    }

    @Tool(description = "Create a new charge definition. chargeAppliesTo: 1=Loan, 2=Savings, 3=Client. " +
            "chargeTimeType: 1=Disbursement, 2=Specified Due Date, 8=Savings Activation, 9=Withdrawal Fee. " +
            "chargeCalculationType: 1=Flat, 2=% of Amount")
    JsonNode createCharge(
            @ToolArg(description = "Name of the charge (e.g. \"Late Payment Fee\")", required = true) String name,
            @ToolArg(description = "Amount of the charge (e.g. \"100\")", required = true) String amount,
            @ToolArg(description = "Currency code (e.g. \"USD\")", required = true) String currencyCode,
            @ToolArg(description = "What the charge applies to: 1=Loan, 2=Savings, 3=Client", required = true) Integer chargeAppliesTo,
            @ToolArg(description = "When the charge is applied: 1=Disbursement, 2=Specified Due Date, 8=Savings Activation, 9=Withdrawal Fee", required = true) Integer chargeTimeType,
            @ToolArg(description = "How the charge is calculated: 1=Flat, 2=% of Amount", required = true) Integer chargeCalculationType,
            @ToolArg(description = "Whether the charge is a penalty (true/false)", required = false) String penalty,
            @ToolArg(description = "Whether the charge is active (true/false)", required = false) String active
    ) throws JsonProcessingException {
        Charge charge = new Charge();
        charge.setName(name);
        charge.setAmount(amount);
        charge.setCurrencyCode(currencyCode);
        charge.setChargeAppliesTo(chargeAppliesTo);
        charge.setChargeTimeType(chargeTimeType);
        charge.setChargeCalculationType(chargeCalculationType);
        charge.setPenalty(Optional.ofNullable(penalty).orElse("false"));
        charge.setActive(Optional.ofNullable(active).orElse("true"));
        charge.setLocale("en");
        charge.setMonthDayFormat("dd MMM");

        ObjectWriter ow = new ObjectMapper().writer().withDefaultPrettyPrinter();
        String jsonCharge = ow.writeValueAsString(charge);
        return mifosXClient.createCharge(jsonCharge);
    }

    @Tool(description = "Update an existing charge definition by its ID")
    JsonNode updateCharge(
            @ToolArg(description = "Charge ID to update (e.g. 1)", required = true) Integer chargeId,
            @ToolArg(description = "New name for the charge", required = false) String name,
            @ToolArg(description = "New amount for the charge", required = false) String amount,
            @ToolArg(description = "Whether the charge is active (true/false)", required = false) String active
    ) throws JsonProcessingException {
        Charge charge = new Charge();
        if (name != null) charge.setName(name);
        if (amount != null) charge.setAmount(amount);
        if (active != null) charge.setActive(active);
        charge.setLocale("en");

        ObjectWriter ow = new ObjectMapper().writer().withDefaultPrettyPrinter();
        String jsonCharge = ow.writeValueAsString(charge);
        return mifosXClient.updateCharge(chargeId, jsonCharge);
    }

    // --- Code Tables Domain ---

    @Tool(description = "List all system codes (dropdown categories like Gender, Client Type, etc.)")
    JsonNode listCodes() {
        return mifosXClient.getCodes();
    }

    @Tool(description = "Get the dropdown values for a specific code by its code ID. " +
            "Use listCodes first to find the code ID, then use this to get its values.")
    JsonNode getCodeValuesById(@ToolArg(description = "Code ID as an integer (e.g. 1 for Customer Identifier)") Integer codeId) {
        return mifosXClient.getCodeValues(codeId);
    }

    @Tool(description = "List all registered data tables in the system (custom fields, additional data)")
    JsonNode listDatatables() {
        return mifosXClient.getDatatables();
    }

    private String getCurrencyCode (String currency) throws JsonProcessingException {
        JsonNode jsonResponse = mifosXClient.getCurrencies();

        CurrencyResponse response = mapper.treeToValue(jsonResponse, CurrencyResponse.class);
        List<Currency> selected = response.getSelectedCurrencyOptions();

        for (Currency c : selected) {
            if (c.getName().equalsIgnoreCase(currency) || c.getCode().equalsIgnoreCase(currency)) {
                return c.getCode();
            }
        }
        return null;
    }

    private Integer getCodeValueId (Integer codeId,String codeValueName) {
        for (JsonNode codeValue : mifosXClient.getCodeValues(codeId)) {
            if (codeValue.get("name").asText().equalsIgnoreCase(codeValueName)) {
                return codeValue.get("id").asInt();
            }
        }
        return null;
    }
    
        @Tool(description = "Get detailed information about a specific loan account, including outstanding balance, " +
            "repayment schedule, current status, and next due date. " +
            "ALWAYS call this tool before processing a repayment, modification, or waiver to ensure the AI has the latest state.")
    JsonNode getLoanAccountDetails(@ToolArg(description = "Loan account ID (e.g. 1)", required = true) Integer loanId) {
        return mifosXClient.getLoanAccountDetails(loanId);
    }

    @Tool(description = "Get the complete transaction history of a specific loan account, including past disbursements, " +
            "repayments, waivers, and penalties applied.")
    JsonNode getLoanTransactions(@ToolArg(description = "Loan account ID (e.g. 1)", required = true) Integer loanId) {
        return mifosXClient.getLoanTransactions(loanId);
    }

    @Tool(description = "Get detailed information about a specific savings account, including current balance, " +
            "interest earned, account status, and linked client details.")
    JsonNode getSavingsAccountDetails(@ToolArg(description = "Savings account ID (e.g. 1)", required = true) Integer savingsId) {
        return mifosXClient.getSavingsAccountDetails(savingsId);
    }

    @Tool(description = "List staff members (e.g., loan officers, branch managers) in the system. " +
            "Use this to find the correct staff ID when assigning a loan officer to a new client or loan application. " +
            "Optionally filter by office ID to find staff at a specific branch.")
    JsonNode listStaff(@ToolArg(description = "Optional Office ID to filter staff (e.g. 1). Leave null to list all staff.", required = false) Integer officeId) {
        return mifosXClient.listStaff(officeId);
    }

    @Tool(description = "List all offices (branches) in the Mifos X system. " +
            "Use this to retrieve valid office IDs and names, which are required when creating new clients, " +
            "opening accounts, or filtering staff and portfolio data by branch.")
    JsonNode listOffices() {
        return mifosXClient.listOffices();
    }
}