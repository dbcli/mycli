Feature: named queries:
  save, use and delete named queries

  Scenario: save, use and delete named queries
     When we connect to test database
      then we see database connected
      when we save a named query
      then we see the named query saved
      when we use a named query
      then we see the named query executed
      when we delete a named query
      then we see the named query deleted

  Scenario: save, use and delete named queries with parameters
     When we connect to test database
      then we see database connected
      when we save a named query with parameters
      then we see the named query saved
      when we use named query with parameters
      then we see the named query with parameters executed
      when we use named query with too few parameters
      then we see the named query with parameters fail with missing parameters
      when we use named query with too many parameters
      then we see the named query with parameters fail with extra parameters

  Scenario: use a named query as a Jinja template
     When we connect to test database
      then we see database connected
      when we save a templated named query
      then we see the named query saved
      when we use a templated named query with attached values
      then we see the attached template values rendered
      when we use a templated named query with split values
      then we see the split template values rendered

  Scenario: decline a destructive named query
     When we query "/favorite save clear_foo DELETE FROM foo"
      then we see the named query saved
      when we query "/favorite run clear_foo"
      and we answer the destructive warning with "n"
      then we see text "Wise choice!"
