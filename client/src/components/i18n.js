import i18n from 'i18next';
import { initReactI18next } from 'react-i18next';

// Translation resources
const resources = {
  en: {
    translation: {
      "switchLabel": "EN",
      "welcomeLabel": "LLM Insight Expert",
      "description": "The intelligent assistant for ad hoc analysis",
      "summary": "The AI-powered tool enables effortless data insights and analysis even without data science expertise. Using large language models (LLMs), the LLM Insight Expert performs data analysis based on a natural language query.",
      "login": "Login",
      "signup": "Sign Up",
      "menu1_name": "Introduction",
      "menu3_name": "Prompting",
      "imprint": "Imprint",
      "privacyPolicy": "Privacy Policy",
      "termofUse": "Terms of Use",
      "logout": "Logout",
      "metadata_table_name": "Table Name",
      "metadata_table_status": "Status",
      "metadata_configuration_status_title": "Metadata Configuration Status",
      "metadata_configuration_status_ok": "Configured",
      "metadata_configuration_status_not_configured": "Not Configured",
      "menu1_section1_title": "LLM Insight Expert - An intelligent assistant for ad-hoc analysis",
      "menu1_section1_summary": "Companies often face the challenge of investing significant resources to extract business-relevant insights from large and complex data sets. Extracting such information for the analysis of, for example, sales trends usually requires specialized skills and a deep understanding of data science. This is where the AI-powered assistant LLM Insight Expert comes in and offers an innovative solution for versatile use in different business areas. The AI tool overcomes the existing challenges of working with data and thus creates an effortless access to important business information for all employees. By integrating an open-source language model (Mistral-7B-Instruct-v0.3), the users of the AI tool have the possibility to query their data sets in natural language. For this, the desired data are first uploaded in CSV format and then the metadata are edited. Then the chatting with the own data can begin. If needed, individual queries can be downloaded as reports in PDF format.",
      "menu1_section2_title": "Sample data: the Pagila DVD-rental database",
      "menu1_section2_summary": "The assistant works on Pagila, an open-source sample database of a DVD-rental business: films, actors, categories, customers, stores, rentals and payments, with addresses in cities across 109 countries. The agent only has read-only access to the data.",
      "menu1_section3_title": "Prompting: Natural Language Data Interaction",
      "menu1_section3_summary": "The Prompting section of the LLM Insight Expert is designed for an uncomplicated and direct data query. For this, users can enter queries in natural language within a chat interface, which are then automatically translated into the database language SQL by the system. The resulting data retrieval is processed and the answers are presented in a clear and relevant structure: Thus, the system can provide simple data set overviews as well as answer more complex queries from different data sets in the context of the respective question. Depending on the type of data available, the answers are displayed in tables and can be visualized by various chart types. This includes, for example, bar, line, pie charts or geographic maps for location data. This functionality of the LLM Insight Expert transforms the data interaction into a more efficient and user-friendly experience and closes the gap between natural language and database queries. Limitation: The AI application is designed to perform database queries (SQL) through natural language and display the information stored in the data sets according to the request. The system is not suitable, however, to perform independent analyses and interpretations of the data. Nor does the AI provide conclusions from the data.",
      "menu1_section4_title": "PDF Reporting: Automatic Documentation",
      "menu1_section4_summary": "With this feature, users can convert the results of their data queries into PDF documents. After the data analysis through the interaction in natural language, the system can automatically compile the results, including text data and visualizations, in a formatted report. This process facilitates the efficient creation of reports that are ready for review, sharing or archiving, and thus increases the productivity of employees and the communication of insights.",
      "menu3_summary": "Please ask your questions. I will translate them into SQL queries and provide you with the relevant information.",
      "get_started": "Get started",
      "new_chat": "New chat",
      "menu3_prompt_sample_ques": "Sample Questions",
      "menu3_prompt_explain_dataset_title": "Where are our customers?",
      "menu3_prompt_explain_dataset_des": "Show customers per city on the map",
      "menu3_prompt_rows_cnt": "Which films are rented the most?",
      "menu3_prompt_rows_cnt_inst": "Show me the top 10",
      "menu3_prompt_selling_products": "How does monthly revenue develop?",
      "menu3_prompt_selling_top_products": "Show total payments per month",
      "menu3_prompt_selling_category": "Which film categories earn the most?",
      "menu3_prompt_selling_category_list": "Show me the top 5 categories by revenue",
      "menu3_new_prompt": "Add new prompt",
    }
  },
  de: {
    translation: {
      "switchLabel": "DE",
      "welcomeLabel": "LLM Insight Expert",
      "description": "Der intelligente Assistent für Ad-hoc-Datenanalysen",
      "summary": "Das KI-gestützte Tool ermöglicht mühelose Dateneinblicke und Analysen auch ohne Data-Science-Expertise. Mithilfe großer Sprachmodelle (engl. LLMs) führt der LLM Insight Expert Datenanalysen auf Basis einer natürlichsprachlichen Abfrage durch.",
      "login": "Anmelden",
      "signup": "Registrieren",
      "menu1_name": "Einführung",
      "menu3_name": "Prompting",
      "imprint": "Impressum",
      "privacyPolicy": "Datenschutz",
      "termofUse": "Nutzungsbedingungen",
      "logout": "Abmeldung",
      "metadata_table_name": "Name der Tabelle",
      "metadata_table_status": "Status",
      "metadata_configuration_status_title": "Status der Metadatenkonfiguration",
      "metadata_configuration_status_ok": "Konfiguriert",
      "metadata_configuration_status_not_configured": "Nicht konfiguriert",
      "menu1_section1_title": "LLM Insight Expert - Ein intelligenter Assistent für Ad-hoc-Analysen",
      "menu1_section1_summary": "Unternehmen stehen oft vor der Herausforderung, erhebliche Ressourcen zu investieren, um aus großen und komplexen Datensätzen geschäftsrelevante Erkenntnisse zu gewinnen. Das Extrahieren solcher Informationen für die Analyse von z. B. Verkaufstrends erfordert in der Regel spezielle Fähigkeiten und ein tiefes Verständnis von Data Science. Hier setzt der KI-gestützte Assistent LLM Insight Expert an und bietet eine innovative Lösung zum vielseitigen Einsatz in unterschiedlichen Unternehmensbereichen. Das KI-Tool überwindet dabei die bestehenden Herausforderungen bei der Arbeit mit Daten und schafft somit einen mühelosen Zugang zu wichtigen Geschäftsinformationen für alle Mitarbeitenden. Durch die Einbindung eines Open-Source-Sprachmodells (Mistral-7B-Instruct-v0.3) haben die Nutzer*innen des KI-Tools die Möglichkeit, ihre Datensätze in natürlicher Sprache zu befragen. Dafür werden die gewünschten Daten zunächst im CSV-Format hochgeladen und anschließend die Metadaten bearbeitet. Dann kann das Chatten mit den eigenen Daten beginnen. Bei Bedarf können einzelne Abfragen als Reports im PDF-Format heruntergeladen werden.",
      "menu1_section2_title": "Beispieldaten: die Pagila-DVD-Verleih-Datenbank",
      "menu1_section2_summary": "Der Assistent arbeitet mit Pagila, einer Open-Source-Beispieldatenbank eines DVD-Verleihs: Filme, Schauspieler*innen, Kategorien, Kund*innen, Filialen, Ausleihen und Zahlungen, mit Adressen in Städten aus 109 Ländern. Der Agent hat nur lesenden Zugriff auf die Daten.",
      "menu1_section3_title": "Prompting: Dateninteraktion in natürlicher Sprache",
      "menu1_section3_summary": "Der Abschnitt ‚Prompting‘ des LLM Insight Expert ist für eine unkomplizierte und direkte Datenabfrage konzipiert. Dafür können Benutzende innerhalb einer Chat-Oberfläche Abfragen in natürlicher Sprache eingeben, die dann vom System automatisch in die Datenbanksprache SQL übersetzt werden. Der resultierende Datenabruf wird verarbeitet und die Antworten werden übersichtlich und relevant strukturiert: So kann das System einfache Datensatzübersichten bereitstellen sowie komplexere Abfragen aus verschiedenen Datensätze im Kontext der jeweiligen Frage beantworten. Je nach Art der vorliegenden Daten werden die Antworten in Tabellen dargestellt und können durch verschiedene Diagrammtypen visualisiert werden. Dies umfasst z. B. Balken-, Linien-, Kreisdiagramme oder geografische Karten für Standortdaten. Diese Funktionalität des LLM Insight Expert verwandelt die Dateninteraktion in eine effizientere und benutzerfreundliche Erfahrung und schließt die Lücke zwischen natürlicher Sprache und Datenbankabfragen. Limitation: Die KI-Anwendung ist darauf ausgerichtet, Datenbankabfragen (SQL) durch natürliche Sprache durchzuführen und die in den Datensätzen hinterlegten Informationen gemäß der Anfrage anzuzeigen. Das System ist hingegen nicht geeignet, um eigenständige Analysen und Interpretationen der Daten durchzuführen. Auch Schlussfolgerungen aus den Daten werden nicht durch die KI bereitgestellt.",
      "menu1_section4_title": "PDF-Berichterstellung: Automatische Dokumentation",
      "menu1_section4_summary": "Mit dieser Funktion können Benutzer*innen die Ergebnisse ihrer Datenabfragen in PDF-Dokumente konvertieren. Nach der Datenanalyse durch die Interaktion in natürlicher Sprache kann das System die Ergebnisse, einschließlich Textdaten und Visualisierungen, automatisch in einem formatierten Bericht zusammenstellen. Dieser Prozess erleichtert die effiziente Erstellung von Berichten, die zur Überprüfung, zum Teilen oder zur Archivierung bereit sind, und steigert auf diese Weise die Produktivität von Mitarbeitenden und die Kommunikation von Erkenntnissen.",
      "menu3_summary": "Bitte stellen Sie Ihre Fragen. Ich werde sie in SQL-Abfragen übersetzen und Ihnen die entsprechenden Informationen aus den Datensätzen zur Verfügung stellen.",
      "get_started": "Los geht's",
      "new_chat": "Neuer Chat",
      "menu3_prompt_sample_ques": "Beispiel-Fragen",
      "menu3_prompt_explain_dataset_title": "Wo sind unsere Kund*innen?",
      "menu3_prompt_explain_dataset_des": "Zeige Kund*innen pro Stadt auf der Karte",
      "menu3_prompt_rows_cnt": "Welche Filme werden am häufigsten ausgeliehen?",
      "menu3_prompt_rows_cnt_inst": "Zeige mir die Top 10",
      "menu3_prompt_selling_products": "Wie entwickelt sich der monatliche Umsatz?",
      "menu3_prompt_selling_top_products": "Zeige die Summe der Zahlungen pro Monat",
      "menu3_prompt_selling_category": "Welche Filmkategorien bringen am meisten Umsatz?",
      "menu3_prompt_selling_category_list": "Zeige mir die Top 5 Kategorien nach Umsatz",
      "menu3_new_prompt": "Neue Eingabeaufforderung hinzufügen",
    }
  }
};

// Initialize i18next
i18n
  .use(initReactI18next)
  .init({
    resources,
    lng: 'de', // Default language
    fallbackLng: 'en', // Fallback language in case the selected language is not available
    interpolation: {
      escapeValue: false // React already does escaping
    }
  });

export default i18n;
