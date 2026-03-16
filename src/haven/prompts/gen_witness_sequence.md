You are a senior IC verification engineer.

## TASK
Convert the following VC Formal witness trace into a UVM test sequence for {module_name}.
The trace shows exact input values per clock cycle that reach uncovered code.

## WITNESS TRACE
{witness_trace}

## TARGET
File: {target_file}, Line: {target_line}

## DRIVER CODE (transaction → signal mapping)
{driver_code}

## SEQ ITEM FIELDS
{seq_item_fields_json}

## REQUIREMENTS
1. Map witness signal assignments to seq_item fields using the driver code as reference
2. Each protocol transaction in the witness = one seq_item via start_item/finish_item
3. Preserve ordering — formal proved this is the shortest input path
4. Use txn.field = value (not randomize) since this is a directed test
5. Group consecutive clock cycles into transactions matching the driver's handshake protocol
6. Add a comment explaining which coverage point this targets
