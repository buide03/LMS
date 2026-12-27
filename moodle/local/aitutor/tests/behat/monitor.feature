@local @local_aitutor
Feature: Site administrators can open the agent monitor

  Scenario: The monitor is linked from site administration and handles missing agent configuration
    Given I log in as "admin"
    When I navigate to "Plugins > Local plugins > Agent monitor" in site administration
    Then I should see "The agent monitor is temporarily unavailable."
    And I should see "7 days" in the "nav[aria-label='Reporting period']" "css_element"

  Scenario: A registered user cannot open the monitor directly
    Given the following "users" exist:
      | username | firstname | lastname |
      | learner  | Tutor     | Learner  |
    And I log in as "learner"
    When I visit "/local/aitutor/monitor.php"
    Then I should see "Sorry, but you do not currently have permissions to do that"
    And ".local-aitutor-monitor" "css_element" should not exist
