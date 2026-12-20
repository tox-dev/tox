``Override`` equality now distinguishes replace (``=``) from append (``+=``) overrides and preserves escaped dots in
namespaces, and ``!=`` delegates to ``object.__ne__`` so other types can handle reflected comparisons.
